"""The village's virtual elder (docs/village-elder.md; 22.11.2026: виртуальный староста): a system agent of one village.
Once a game day (and once more when the village climbs a step of its ladder) code builds the village's whole picture
from files — a digest ending in a numbered list of levers — one model call without tools reads it and answers JSON;
code keeps only what its white list allows and writes the tasks through eldertasks.py, plus at most two orders (a
building on the board, a request to the village architect) and two priority changes of open projects.

The elder never speaks to residents or players: no game chat, no notes to residents, no orders to bodies, no items, zones,
plots or purpose. It talks only with the admin, in the admin panel (chat_say / chat_list / chat_tick, 22.11.2026: окно
разговора со старостой): claudebots/elder/<vid>/{chat.jsonl, chat/<image id>.png, vision.json}.

  python claudebot/village_elder.py --data D status
  python claudebot/village_elder.py --data D digest <vid>          # print the digest, no call
  python claudebot/village_elder.py --data D run <vid> [--dry [--force]]   # call now (--dry: the run files and a log row)
  python claudebot/village_elder.py --data D on <vid> | off <vid>
  python claudebot/village_elder.py --data D model <vid> sonnet|opus|haiku

Files: claudebots/elder/<vid>/{config.json, state.json, tasks.json, runs/<day>-<n>-{digest.txt,answer.json,applied.json}},
claudebots/elder/log.jsonl (a line a call), claudebots/elder/run.lock (one run at a time).
"""
import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import eldertasks  # noqa: E402
import items  # noqa: E402
import jsonio  # noqa: E402

SYSTEM_FILE = os.path.join(HERE, "ELDER.md")
MODELS = ("sonnet", "opus", "haiku")
DEFAULT_MODEL = "sonnet"
RUN_BUDGET = 0.5            # dollars at most per call (the CLI's own cap)
RUN_TIMEOUT = 240
DAY_BUDGET = 1.0            # dollars a village a real day (config «budgetDayUsd»)
FRESH = 120                 # admin-players.json younger than this: the server is up, its calendar runs
HOUR_FROM = 5               # the day's run comes in the game's morning
EVERY = 60                  # the service's part ticks this often
TASKS_MOST = eldertasks.TASKS_MOST
POSTPONE_MOST = eldertasks.POSTPONE_MOST
ORDERS_MOST = 2             # build + architect in a run
PRIORITY_MOST = 2           # priority changes of open projects in a run
DAYS_DEFAULT, DAYS_MOST = 2, 4
TITLE_MAX, WHY_MAX = 60, 160
GOAL_MOST = 64
DIGEST_MAX = 12000          # characters: ~4.5 thousand tokens of Russian text (10000 till 23.11: the live village's digest
                            # stood at 9800 and the players' requests never fitted)
LADDER_LEVERS, PROJECT_LEVERS = 10, 8
CLOSED_KEEP = 40            # closed tasks kept in tasks.json for the history
TEXT_CUT = 6000             # last_run_texts: each text cut to this
# Needs of the work layer that are no village's: a player's errand, a resident's own goal (22.11.2026: виртуальный староста).
NEEDS_SKIP = ("поручение", "своя цель")
NEED_TITLES = {"посуда": "слепить и обжечь посуду", "еда-рыба": "наловить рыбы", "еда-охота": "добыть дичи",
               "еда-сбор": "собрать ягод и съедобного", "еда-корни": "накопать корней", "готовка": "сварить еды на всех",
               "растопка": "запасти растопки", "навес": "поставить навес", "хлеб": "испечь хлеба",
               "короб": "сделать короб для запасов", "огород": "поработать на огороде", "семена": "запасти семян",
               "скот": "заняться скотом", "погреб": "выкопать погреб", "медь-жила": "добыть меди из жилы",
               "олово-шахта": "добыть олова в шахте", "железо-шахта": "добыть железной руды",
               "стадия": "сделать недостающее для нового ремесла", "стройка": "строить заказанное",
               "рогоз на короб": "нарезать рогоза на короб", "доска": "напилить досок",
               "впрок-рубка": "нарубить брёвен впрок", "впрок-дрова": "наколоть дров впрок",
               "впрок-глина": "накопать глины впрок", "впрок-палки": "наломать палок в роще впрок",
               "разведка": "разведать округу"}
# Words a resident must never read about the elder or its workings (beside speechcheck / internalroles).
OWN_RX = re.compile(r"старост\w*|систем\w*|рычаг\w*|сводк\w*|\b[LNPG]\d+\b|\bлевер\w*", re.I)
_lock = threading.Lock()
_switched = {"on": False}
# The admin's chat with the elder (22.11.2026: окно разговора со старостой; docs/village-elder.md «Разговор админа…»).
CHAT_SYSTEM_FILE = os.path.join(HERE, "ELDER_CHAT.md")
CHAT_BY = "admin-chat"      # tasks.json «by» of a task the admin's chat set
DUTY_BAGS = "bags"          # tasks.json «by» of the elder's duty of bags on the back (bagduty.DUTY_BY)
DUTY_ARMS = "arms"          # … of the duty of a weapon carried, a spear against the beasts (armsduty.DUTY_BY)
DUTY_STORE = "store"        # … of the duty «склад и место»: room in the bags and the stores (storeduty.DUTY_BY)
CHAT_TEXT_MAX = 4000        # characters of an admin's message
CHAT_REPLY_MAX = 1500
CHAT_IMAGES_MOST = 2        # images a message (the model call takes at most two)
IMAGE_MAX = 5 * 1024 * 1024
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
IMAGE_ID_RX = re.compile(r"^[0-9a-f]{8,32}$")
CHAT_HISTORY = 12           # messages of the talk given to the call
CHAT_ARCHITECT_MOST = 2     # architect requests a message may make
CHAT_ACTIONS_MOST = 8
DIGEST_CACHE = 600          # seconds a village's digest is reused by the chat
VISION_MAX = 1200
ARCH_TEXT_MAX, ARCH_NOTE_MAX = 600, 600
_digests = {}               # (data, vid) -> (built at, text, levers, info)


# ---- files ----

def root(data):
    return os.path.join(data, "claudebots", "elder")


def vdir(data, vid):
    return eldertasks.folder(data, vid)


def _read(path, default=None):
    return jsonio.read(path, default)


def _write(path, obj):
    jsonio.write(path, obj, indent=1)


def _write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _jsonl(path, n=None):
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return []
    out = []
    for line in lines[-n:] if n else lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            out.append(r)
    return out


def config(data, vid):
    c = _read(os.path.join(vdir(data, vid), "config.json"), {}) or {}
    if c.get("model") not in MODELS:
        c["model"] = DEFAULT_MODEL
    try:
        c["budgetDayUsd"] = float(c.get("budgetDayUsd", DAY_BUDGET))
    except (TypeError, ValueError):
        c["budgetDayUsd"] = DAY_BUDGET
    return c


def _set_config(data, vid, **kv):
    path = os.path.join(vdir(data, vid), "config.json")
    c = _read(path, {}) or {}
    c.update(kv)
    _write(path, c)
    return config(data, vid)


def set_model(data, vid, model):
    if model not in MODELS:
        raise ValueError("модель старосты: sonnet, opus или haiku")
    return _set_config(data, vid, model=model)


BUDGET_MOST = 20.0


def set_budget(data, vid, usd):
    try:
        usd = float(usd)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("бюджет — число долларов, например 1.0")
    if not math.isfinite(usd) or usd < 0 or usd > BUDGET_MOST:
        raise ValueError("бюджет старосты на сутки — от 0 до %g $" % BUDGET_MOST)
    return _set_config(data, vid, budgetDayUsd=round(usd, 2))


def _fnum(x):
    """A finite float or None (garbled numbers, nan, inf: None)."""
    try:
        f = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _int(x, default, lo, hi):
    """An int clamped to lo…hi; anything not a finite number — default."""
    f = _fnum(x)
    if f is None or isinstance(x, bool):
        return default
    return max(lo, min(hi, int(f)))


def state(data, vid):
    s = _read(os.path.join(vdir(data, vid), "state.json"), {}) or {}
    s.setdefault("nextId", 1)
    return s


def save_state(data, vid, s):
    _write(os.path.join(vdir(data, vid), "state.json"), s)
    return s


def _log(data, rec):
    with _lock:
        jsonio.append_line(os.path.join(root(data), "log.jsonl"), dict({"t": round(time.time(), 1)}, **rec))


def spent_day(data, vid, now=None):
    """Dollars this village's elder spent since local midnight (as overseer.spent_day)."""
    now = time.time() if now is None else now
    midnight = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
    total = 0.0
    for e in _jsonl(os.path.join(root(data), "log.jsonl")):
        t, cost = _fnum(e.get("t") or 0), _fnum(e.get("cost") or 0)
        if str(e.get("vid")) == str(vid) and t is not None and cost is not None and midnight <= t <= now + 1:
            total += cost
    return total


# ---- the clock and who lives ----

def clock(data, now=None):
    """(game day, game hour, fresh) from admin-players.json; (None, None, False) when it cannot be read."""
    now = time.time() if now is None else now
    p = _read(os.path.join(data, "admin-players.json"), {}) or {}
    cal = p.get("cal") or {}
    day, hour = cal.get("days"), cal.get("hour")
    fresh = isinstance(p.get("ts"), (int, float)) and now - float(p["ts"]) <= FRESH
    return (int(day) if isinstance(day, (int, float)) else None,
            float(hour) if isinstance(hour, (int, float)) else None, bool(fresh))


def _bots(data):
    d = _read(os.path.join(data, "claudebots", "bots.json"), {}) or {}
    return {str(b["id"]): b for b in d.get("bots") or [] if isinstance(b, dict) and "id" in b}, d


def living(data, vid, board=None):
    """{bot id: name} of the village's residents who live: in bots.json, not dead for good, not being removed, with a
    mind (the soul on, or a brain other than «none»)."""
    import village
    b = board if board is not None else village.load(data)
    bots, doc = _bots(data)
    try:
        import permadeath
        dead = permadeath.dead_ids(data, doc)
    except Exception:      # noqa: BLE001
        dead = set()
    out = {}
    for k in village.residents(b, vid):
        e = bots.get(str(k))
        if not e or e.get("removing") or int(k) in dead:
            continue
        soul_on = bool((_read(os.path.join(data, "claudebots", str(k), "soul.json"), {}) or {}).get("on"))
        if soul_on or str(e.get("brain") or "agent") not in ("none", "manual"):
            out[str(k)] = e.get("name") or village.member_name(b, k)
    return out


def any_on(data):
    """Whether any village has its elder on (the service's heartbeat)."""
    import village
    try:
        b = village.load(data)
    except Exception:      # noqa: BLE001
        return False
    return any(village._agent_flag(v, "elder") for v in b.get("villages") or [])


# ---- small text helpers ----

def _cut(s, n):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def _sentence(s, n=WHY_MAX):
    s = " ".join(str(s or "").split())
    m = re.search(r"[.!?…](\s|$)", s)
    if m:
        s = s[:m.start() + 1]
    return _cut(s, n)


def bad_words(text):
    """The word that makes a resident's text not go (the elder or the system named), or None."""
    import internalroles
    import speechcheck
    t = str(text or "")
    return speechcheck.system_words(t) or internalroles.word(t) or (OWN_RX.search(t).group(0) if OWN_RX.search(t) else None)


def _norm(name):
    return " ".join(str(name or "").lower().replace("ё", "е").split())


def _mins(t, now):
    try:
        m = int(max(0, now - float(t)) // 60)
    except (TypeError, ValueError):
        return "?"
    return "%d мин" % m if m < 120 else "%d ч" % (m // 60) if m < 2880 else "%d дн." % (m // 1440)


# ---- the levers ----

def need_rows():
    """[(name, key)] of the work layer's needs (villageneeds.NEEDS), without those that are no village's."""
    try:
        import villageneeds
        rows = [(n[0], (n[1] or ("", ""))[0]) for n in villageneeds.NEEDS]
    except Exception:      # noqa: BLE001
        rows = [(n, "") for n in NEED_TITLES]
    return [(n, k) for n, k in rows if n not in NEEDS_SKIP]


def _blk(block, lid):
    b = (block or {}).get(lid)
    return " | сейчас не выходит (×%d за день): %s" % (b["n"], b["why"]) if b else ""


OFFER_SINCE = 1800          # seconds of the work layer's journal that tell whether a need is open now


def _arg_words(key, arg):
    """«цель медный_топор ×1» of a candidate's key and arg."""
    a = str(arg or "")
    a = re.sub(r"\*(\d+)$", r" ×\1", a)
    return ("%s %s" % (key or "", a)).strip()


def offers(data, bots, now=None, since=None):
    """{need: {"open": words or None, "refused": reason or None}} of the work layer's journal (brain/work.jsonl) of the
    residents in the last OFFER_SINCE seconds: a need is open when some resident's layer weighed a candidate of it and did
    not refuse it; refused — it appeared only among the refused. None when no resident's layer wrote anything lately
    (whether a need is open is not known). 22.11.2026: the first live run assigned «стадия» and «погреб», which the layer
    offered nobody that day — nothing reached the residents."""
    now = time.time() if now is None else now
    since = now - OFFER_SINCE if since is None else since
    head2need, opened, refused, seen = {}, {}, [], False
    for k in bots:
        for r in _jsonl(os.path.join(data, "claudebots", str(k), "brain", "work.jsonl"), 3000):
            t = _fnum(r.get("t") or 0) or 0
            if t < since:
                continue
            if r.get("kind") not in ("give", "none") and not r.get("top"):
                continue                    # (an «end» or «aim» row weighs no candidates: it tells nothing of the needs)
            seen = True
            ref_heads = set()
            if r.get("kind") == "none":
                lines = re.split(r"; (?=[^;—]{1,80} — )", str(r.get("why") or ""))
            else:
                lines = [str(x) for x in r.get("refused") or []]
            for part in lines:
                head, sep, why = part.partition(" — ")
                if sep:
                    refused.append((head.strip(), why.strip()))
                    ref_heads.add(head.strip())
            cands = [x for x in r.get("top") or [] if isinstance(x, dict)]
            if r.get("kind") == "give" and r.get("need"):
                cands.insert(0, {"key": r.get("key"), "arg": r.get("arg"), "need": r.get("need"), "given": True})
            for c in cands:
                need = str(c.get("need") or "")
                if not need:
                    continue
                head = _head(c.get("key"), c.get("arg"))
                head2need.setdefault(head, need)
                if c.get("given") or head not in ref_heads:
                    opened.setdefault(need, _arg_words(c.get("key"), c.get("arg")))
    if not seen:
        return None
    # (a refused line names its candidate by «key arg» only: the need is the one the same words had in a «top», or the
    # only need of the layer with that key — «цель» is every goal's, no need's own)
    static = {}
    for name, key in need_rows():
        static.setdefault(key, []).append(name)
    out = {n: {"open": w, "refused": None} for n, w in opened.items()}
    for head, why in refused:
        need = head2need.get(head)
        if not need and head and head.split(" ")[0] != "цель" and len(static.get(head, [])) == 1:
            need = static[head][0]
        if need and need not in out:
            out[need] = {"open": None, "refused": _cut(why, BLOCK_CUT)}
    return out


def _work_levers(data, vid, out, lines, notes):
    """W-levers: the village's charcoal pits READY and not dug out (works.json, Ready.cs), each a goal «уголь ×N» for the
    one who lit it; ready kilns and bloomeries told as information only — no goal takes just their ware (22.11.2026: the
    first live run gave «забрать уголь из ям» to an unrelated lever: no such lever existed)."""
    import goals
    import skilltree
    import village
    import works
    b = village.load(data)
    mates = {str(k) for k in village.residents(b, vid)}
    alive = living(data, vid, b)
    got = skilltree.find("уголь")
    tid = got[1] if got and got[0] == "tree" else None
    i = 0
    for w in works.rows(data):
        if w.get("state") != "ready" or str(w.get("bot")) not in mates:
            continue
        owner = str(w.get("bot"))
        name = alive.get(owner) or w.get("name") or owner
        at = ",".join(str(v) for v in w["pos"])
        if w.get("kind") == "charcoal" and tid:
            m = re.search(r"about (\d+)", str(w.get("what") or ""))
            n = max(1, min(GOAL_MOST, int(m.group(1)))) if m else 8
            i += 1
            lid = "W%d" % i
            arg = goals.arg_of(tid, n)
            out[lid] = {"kind": "goal", "ref": "work:%s:%s" % (w.get("kind"), at), "need": None, "key": "цель", "arg": arg,
                        "title": "выкопать готовый уголь из ямы", "why": "", "whoFixed": [owner] if owner in alive else []}
            lines.append("%s — забрать уголь из угольной ямы %s (у %s, около %d угля); дело хозяину ямы%s" % (
                lid, name, at, n, "" if owner in alive else " — он не живёт здесь, возьмёт кто свободен"))
        else:
            notes.append("готово и не забрано: %s у %s (%s)%s" % (works.KIND_RU.get(w.get("kind"), w.get("kind")), at, name,
                                                                 " — " + _cut(w.get("what"), 60) if w.get("what") else ""))


def levers(data, vid, lad=None, view=None, block=None, offer=False):
    """(lines, {lever id: {kind, ref, need, key, arg, title, why, project?}}, notes): what the elder may assign.
    block — {lever id: {n, why}} (blockers()): printed on the lever's own line. offer — offers() (False: read here)."""
    import ladder
    import village
    lad = ladder.read(data, vid) if lad is None else lad
    if view is None:
        view = village.view(village.load(data), place=vid)
    if offer is False:
        try:
            offer = offers(data, living(data, vid))
        except Exception:      # noqa: BLE001 — not known: the needs listed by name
            offer = None
    out, lines, notes = {}, [], []
    rows, seen = [], set()
    for r in list(lad.get("gaps") or []) + list(lad.get("signs") or []) + list(lad.get("season_wait") or []):
        if r.get("met") is True or r.get("id") in seen:
            continue
        seen.add(r.get("id"))
        if r.get("wait"):
            notes.append("ждёт сезона (%s): %s" % (r["wait"], r.get("text")))
            continue
        if r.get("how") == ladder.NOT_YET or not r.get("key"):
            notes.append("не умеем: %s" % r.get("text"))
            continue
        rows.append(r)
    for i, r in enumerate(rows[:LADDER_LEVERS], 1):
        lid = "L%d" % i
        out[lid] = {"kind": "ladder", "ref": "ladder:%s" % r["id"], "need": "лестница:%s" % r["id"], "key": r.get("key"),
                    "arg": r.get("arg") or "", "title": _cut(r.get("text"), TITLE_MAX), "why": r.get("why") or "",
                    "sign": r["id"]}
        lines.append("%s — %s%s%s%s" % (lid, r.get("text"), " (не знаю, есть ли)" if r.get("met") is None else "",
                                        " — " + _cut(r["why"], 90) if r.get("why") else "", _blk(block, lid)))
    for i, (name, key) in enumerate(need_rows(), 1):
        out["N%d" % i] = {"kind": "need", "ref": "need:%s" % name, "need": name, "key": key or None, "arg": "",
                          "title": NEED_TITLES.get(name, name), "why": ""}
    nkeys = [k for k in out if k.startswith("N")]
    if nkeys and offer is None:
        lines.append("Нужды (слой работы последние %d мин ничего не взвешивал — открыты ли, не знаю): " % (OFFER_SINCE // 60)
                     + "; ".join("%s %s" % (k, out[k]["need"]) for k in nkeys))
        lines += ["%s %s%s" % (k, out[k]["need"], _blk(block, k)) for k in nkeys if _blk(block, k)]
    elif nkeys:
        # One line a lever: open (what it would be now), not coming out (why), or — at the end, on one line — not open.
        closed = []
        for k in nkeys:
            v, o = out[k], offer.get(out[k]["need"]) or {}
            if o.get("open"):
                v["offer"] = "open"
                lines.append("%s %s — открыта, сейчас это: %s%s" % (k, v["need"], o["open"], _blk(block, k)))
            elif _blk(block, k):
                v["offer"] = "refused"
                lines.append("%s %s%s" % (k, v["need"], _blk(block, k)))
            elif o.get("refused"):
                v["offer"] = "refused"
                lines.append("%s %s — сейчас не выходит: %s" % (k, v["need"], o["refused"]))
            else:
                v["offer"] = "closed"
                closed.append("%s %s" % (k, v["need"]))
        if closed:
            lines.append("Не открыты сейчас: " + "; ".join(closed))
    for i, p in enumerate(village.projects(view)[:PROJECT_LEVERS], 1):
        lid = "P%d" % i
        out[lid] = {"kind": "project", "ref": "project:%s" % p["id"], "need": "стройка", "key": "стройка", "arg": str(p["id"]),
                    "title": _cut("построить: %s" % (p.get("title") or p.get("kind")), TITLE_MAX), "why": p.get("why") or "",
                    "project": p["id"]}
        lines.append("%s — заказ %s%s" % (lid, _cut(village.project_line(p), 150), _blk(block, lid)))
    try:
        _work_levers(data, vid, out, lines, notes)
    except Exception:      # noqa: BLE001 — no works list: no W-levers
        pass
    lines.append("G — цель «вещь ×N»: {\"lever\": \"G\", \"goal\": \"<вещь>\", \"n\": 1…%d} (вещь, которую умеют делать по шагам)" % GOAL_MOST)
    return lines, out, notes


def goal_lever(name, n):
    """A lever for a goal «вещь ×N», or (None, why not)."""
    import goals
    import skilltree
    f = _fnum(n if n is not None else 1)
    if f is None:
        return None, "число не читается"
    n = int(f)
    if not 1 <= n <= GOAL_MOST:
        return None, "число вне 1…%d" % GOAL_MOST
    got = skilltree.find(str(name or ""))
    if not got or got[0] != "tree":
        return None, "нет такой цели: %s" % _cut(name, 40)
    tid = got[1]
    arg = goals.arg_of(tid, n)
    return {"kind": "goal", "ref": "goal:%s" % arg, "need": None, "key": "цель", "arg": arg,
            "title": _cut("сделать: %s ×%d" % (tid, n), TITLE_MAX), "why": ""}, None


# ---- what blocks a lever (22.11.2026: a dry run on a live village assigned «навес над очагом» the work layer had failed to
# start 870 times that day — «у деревни нет очага»: the reason was cut in section 11 and absent from the lever) ----

BLOCK_CUT = 220
BLOCKED_MOST = 5            # the answer's «blocked» rows kept
DAY_SEC = 86400


def _head(key, arg):
    return ("%s %s" % (key or "", arg or "")).strip()


def _clean_reason(reason, lv):
    """The reason without what repeats the lever (the goal's own title before a colon), cut from the end only."""
    r = " ".join(str(reason or "").split())
    names = {_norm(lv.get("title")), _norm(str(lv.get("arg") or "").split("*")[0].replace("_", " "))}
    names |= {_norm(lv.get("need"))} if lv.get("need") else set()
    segs = r.split(": ")
    r = ": ".join(s for i, s in enumerate(segs) if not (i < 3 and i < len(segs) - 1 and _norm(s) in names))
    return _cut(r, BLOCK_CUT)


def none_parts(data, bots, now, since=None):
    """[(bot, head, reason)] of the work layer's «none» rows of the last day: every refused candidate «<key arg> — <why>»."""
    since = now - DAY_SEC if since is None else since
    out = []
    for k in bots:
        for r in _jsonl(os.path.join(data, "claudebots", str(k), "brain", "work.jsonl"), 3000):
            t = _fnum(r.get("t") or 0) or 0
            if r.get("kind") != "none" or t < since:
                continue
            # (a reason may hold «; » itself: a new part begins only where a «<key arg> — » head follows)
            for part in re.split(r"; (?=[^;—]{1,80} — )", str(r.get("why") or "")):
                head, sep, why = part.partition(" — ")
                out.append((k, head.strip() if sep else "", (why if sep else part).strip()))
    return out


def blockers(data, vid, bots, lv, now=None, parts=None):
    """{lever id: {n, why}}: the most frequent recent reason a lever could not be started or failed, with a count — the
    work layer's «none» rows, the bookings «fail:» of the village and its residents, the last failed occupation."""
    import booking
    import occupation
    now = time.time() if now is None else now
    parts = none_parts(data, bots, now) if parts is None else parts
    fails = {}
    for key, r in booking.rows(data, "fail:", now).items():
        bits = key.split(":", 2)
        if len(bits) == 3 and (bits[1] == "v%s" % vid or bits[1][1:] in bots):
            fails.setdefault(bits[2], []).append(r)
    hist = {k: occupation.recent_history(data, k, 40) for k in bots}
    out = {}
    for lid, v in lv.items():
        heads = {_head(v.get("key"), v.get("arg"))} - {"", "цель"}     # (a bare «цель» is every goal: no lever's own)
        shared = v.get("kind") == "project"                             # («стройка» is every project's need)
        counts = {}
        for _, head, why in parts:
            if head in heads:
                counts[why] = counts.get(why, 0) + 1
        for r in [] if shared else fails.get(str(v.get("need") or ""), []):
            w = str(r.get("why") or "")
            counts[w] = counts.get(w, 0) + _int(r.get("k"), 1, 1, 10 ** 6)
        for k, rows in hist.items():
            bad = [r for r in rows if r.get("status") == "failed" and (_fnum(r.get("ended") or 0) or 0) >= now - DAY_SEC
                   and ((v.get("need") and not shared and r.get("need") == v["need"]) or _head(r.get("what"), r.get("arg")) in heads)]
            if bad:
                w = str(bad[-1].get("result") or bad[-1].get("why") or "")
                counts[w] = counts.get(w, 0) + len(bad)
        counts.pop("", None)
        if counts:
            why = max(counts.items(), key=lambda kv: kv[1])[0]
            out[lid] = {"n": sum(counts.values()), "why": _clean_reason(why, v)}
    return out


# ---- the check of the last tasks (24.11.2026, the owner: «староста прежде чем выдавать новое задание должен проверять
# выполнение старого». Тест-100: 261 tasks, 9% done, 78% closed «заменено» — every daily list closed the open tasks it did
# not repeat, unseen; 93 of those 202 came back later under a new id, the same work with other residents named) ----

CHECK_WORDS = {"done": "сделано", "doing": "делается", "stuck": "застряло", "idle": "не брали", "wrong": "уже не к месту"}
# An occupation «done» that did nothing (the body found nothing to do here, had tried before…) is no proof of the work.
NOTHING_RX = re.compile(r"не нашл|нечего|не за что|не вышло|не выходит|пробовал|ничего не", re.I)
OCC_TAIL = 400              # lines of a resident's occupations.jsonl the check reads
EXPIRED_GRACE = 2           # game days past its end an open task no run has decided on is closed by the check itself
CHECKS_KEEP = 6             # a task's «checks» history kept
OCC_RU = {"failed": "не вышло", "stopped": "бросил(а)", "done": "ничего не сделано", "parked": "ждёт печи"}
STANDING = (CHAT_BY, DUTY_BAGS, DUTY_ARMS, DUTY_STORE)


def _occ_match(t, r):
    """Whether an occupation row is work on the task: begun for it («староста:<id>»), or the same work begun otherwise (the
    resident's own choice of the same need, the same goal, the same order) — the check counts both."""
    need = str(r.get("need") or "")
    if need == eldertasks.need_key(t):
        return True
    kind, tneed = t.get("kind"), str(t.get("need") or "")
    what, arg = str(r.get("what") or ""), str(r.get("arg") or "")
    if kind == "goal":
        return what == "цель" and bool(t.get("arg")) and arg == str(t["arg"])
    if kind == "project":
        title = str(t.get("title") or "").partition(": ")[2]            # («построить: <title>»; «стройка» is every order's)
        return what == "стройка" and (arg == str(t.get("project")) or bool(title) and "«%s»" % title in str(r.get("why") or ""))
    if tneed and need in (tneed, "своё:" + tneed):
        return True
    key, targ = str(t.get("key") or ""), str(t.get("arg") or "")
    return bool(key) and what == key and arg == targ and (key != "цель" or bool(targ))


def _now_doing(data, bid, now):
    """The resident's occupation now (occupation.json, its need from the detail), or None; one begun after `now` is not
    now's (a replay of an old run)."""
    cur = _read(os.path.join(data, "claudebots", str(bid), "brain", "occupation.json"), {}) or {}
    if not isinstance(cur, dict) or not cur.get("what") or cur.get("status") in ("done", "failed", "stopped"):
        return None
    began = _fnum(cur.get("started") or 0) or 0
    if began and began > now + 60:
        return None
    return dict(cur, need=(cur.get("detail") or {}).get("need") or cur.get("need"))


def _lack(why):
    m = re.search(r"не хватает:\s*(.+)", str(why or ""))
    return _cut(m.group(1), 90) if m else ""


def _daily_open(rec):
    return [t for t in rec.get("tasks") or [] if t.get("status", "open") == "open" and t.get("by") not in STANDING]


def check_tasks(data, vid, day, bots, now=None, lad=None, view=None, lv=None, block=None, rec=None, names=None):
    """{task id: check} of the open tasks of the daily runs (the admin's chat's and the standing duties apart): what came of
    each, by the world and the residents' own records — {state, why, who (names), doing (names), expired, age, help}.
    state: done — its ladder sign met, its order built, an occupation for it ended with something done; wrong — its order
    is gone from the board; doing — someone is at it now; stuck — taken and it did not come out, or it cannot begin (the
    lever's reason now), or everyone named is gone; idle — nobody took it. help (stuck / idle): who is free now and what
    is missing — the elder's way to help instead of replacing it. lv / block — this run's levers and blockers (its reason
    now, its offer); lad / view — the ladder and the board (read when None)."""
    import ladder
    import village
    now = time.time() if now is None else now
    rec = eldertasks.load(data, vid) if rec is None else rec
    opened = _daily_open(rec)
    if not opened:
        return {}
    lad = ladder.read(data, vid) if lad is None else lad
    if view is None and any(t.get("kind") == "project" for t in opened):
        view = village.view(village.load(data), place=vid)
    lv = lv or {}
    names = dict(names or {}, **bots)
    ref2lid = {x.get("ref"): k for k, x in lv.items() if x.get("ref")}
    hist = {b: _occ_all(data, b) for b in bots}
    cur = {b: _now_doing(data, b, now) for b in bots}
    on_task = {str(w) for t in opened for w in t.get("who") or []}
    free = [b for b in bots if cur.get(b) is None and b not in on_task]
    out = {}
    for t in opened:
        made = _fnum(t.get("made") or 0) or 0
        who = [str(w) for w in t.get("who") or []]
        gone = [w for w in who if w not in bots]
        nk = eldertasks.need_key(t)
        ended, doing = [], []
        for b, rows in hist.items():
            for r in rows:
                if not _occ_match(t, r):
                    continue
                began, end = _fnum(r.get("started") or 0) or 0, _fnum(r.get("ended") or 0) or 0
                if (made and (end or began) < made - 60) or (began and began > now):
                    continue
                if (end and end > now) or r.get("status") == "parked":
                    doing.append((b, r))            # (running at `now` — a replay — or put by till its kiln is done)
                else:
                    ended.append((b, r))
            c = cur.get(b)
            if c is not None and _occ_match(t, c) and all(x[0] != b for x in doing):
                doing.append((b, c))
        ended.sort(key=lambda x: _fnum(x[1].get("ended") or 0) or 0)
        lid = ref2lid.get(t.get("ref"))
        blk = (block or {}).get(lid) if lid else None
        offer = (lv.get(lid) or {}).get("offer") if lid else None
        kind, state_, why = t.get("kind"), None, ""
        if kind == "ladder" and lad:
            if _sign_met(lad, t.get("sign")) is True:
                state_, why = "done", "знак лестницы выполнен"
        elif kind == "project" and t.get("project") is not None:
            p = next((p for p in (view or {}).get("projects") or [] if p.get("id") == t["project"]), None)
            if p and p.get("state") == "done":
                state_, why = "done", "заказ построен"
            elif p is None or p.get("state") == "dropped":
                state_, why = "wrong", "заказа больше нет на доске"
        if state_ is None and kind != "project" and not (kind == "ladder" and lad):
            good = [(b, r) for b, r in ended if r.get("status") == "done" and not NOTHING_RX.search(str(r.get("result") or ""))]
            if good:
                b, r = good[-1]
                state_, why = "done", "%s: %s" % (names.get(b, b), _cut(r.get("result") or "сделано", 90))
        if state_ is None and doing:
            state_ = "doing"
            why = "сейчас: " + ", ".join("%s (%s)" % (names.get(b, b), _cut(r.get("what"), 30)) for b, r in doing[:3])
        if state_ is None and ended and kind == "project":
            # (an order is built in goes: a go ended with something done is progress, not a failure — the board says done)
            part = [(b, r) for b, r in ended if r.get("status") == "done" and not NOTHING_RX.search(str(r.get("result") or ""))]
            if part:
                b, r = part[-1]
                fresh = (_fnum(r.get("ended") or 0) or 0) >= now - DAY_SEC
                state_ = "doing" if fresh else "idle"
                why = "%s: заход стройки кончен (%s), заказ ещё не готов%s" % (
                    names.get(b, b), _cut(r.get("result") or "сделано", 80), "" if fresh else "; с тех пор никто не строит")
        if state_ is None and ended:
            b, r = ended[-1]
            took = sorted({names.get(x[0], x[0]) for x in ended})
            state_ = "stuck"
            st_ru = OCC_RU.get(r.get("status"), r.get("status") or "?")
            if r.get("status") == "done" and kind == "ladder" and not NOTHING_RX.search(str(r.get("result") or "")):
                st_ru = "кончил(а), а знак лестницы не выполнен"
            why = "брали %d× (%s), последний — %s: %s%s" % (
                len(ended), ", ".join(took[:3]), names.get(b, b), st_ru,
                " — " + _cut(r.get("result") or r.get("why"), 90) if (r.get("result") or r.get("why")) else "")
            if blk:
                why += "; сейчас не выходит: " + _cut(blk["why"], 120)
        if state_ is None:
            if blk:
                state_, why = "stuck", "не начать: " + _cut(blk["why"], 140)
            elif offer == "closed":
                state_, why = "idle", "никто не брал: слой работы её сейчас никому не предлагает"
            else:
                busy = ["%s занят(а): %s" % (names.get(w, w), _cut(cur[w].get("what"), 30)) for w in who if cur.get(w)]
                state_, why = "idle", "никто не брал" + ("; " + "; ".join(busy) if busy else "")
        if gone and state_ not in ("done", "wrong"):
            why += "; не живут здесь: " + ", ".join(names.get(w, w) for w in gone)
            if len(gone) == len(who):
                state_ = "stuck"
        until = _int(t.get("until"), day if day is not None else 0, -10 ** 9, 10 ** 9)
        age = (day - _int(t.get("from"), day, -10 ** 9, 10 ** 9)) if day is not None else 0
        help_ = ""
        if state_ == "stuck" or (state_ == "idle" and age >= 1):
            bits = []
            others = [names.get(b, b) for b in free if b not in who][:3]
            if others:
                bits.append("свободны сейчас: " + ", ".join(others))
            lack = _lack(blk["why"] if blk else why)
            if lack:
                bits.append("не хватает: " + lack)
            help_ = "; ".join(bits)
        out[str(t["id"])] = {"state": state_, "why": _cut(why, 300), "who": [names.get(w, w) for w in who],
                             "doing": [names.get(b, b) for b, _ in doing], "expired": day is not None and until < day,
                             "age": age, "help": help_, "lever": lid, "nk": nk}
    return out


def _occ_all(data, bid, n=OCC_TAIL):
    import occupation
    return occupation.recent_history(data, bid, n)


def _note_check(t, c, day):
    """The check recorded on the task (tasks.json): «check» the last, «checks» the history of its states."""
    t["check"] = {"d": day, "s": c["state"], "why": _cut(c["why"], 200)}
    hist = [h for h in t.get("checks") or [] if isinstance(h, dict)]
    if not hist or (hist[-1].get("d"), hist[-1].get("s")) != (day, c["state"]):
        hist.append({"d": day, "s": c["state"]})
    t["checks"] = hist[-CHECKS_KEEP:]


def _close(t, status, why, day, run_id, by):
    """Closes a task with its reason: «note» (the panel's line) and «closed» {d, run, by, why} — by «проверка» (the check:
    done, its order gone, long past its days), «староста» (the elder's answer, its own reason) or «место» (a more urgent
    new task took its place)."""
    t["status"], t["note"] = status, _cut(why, 200)
    t["closed"] = {"d": day, "run": run_id, "by": by, "why": _cut(why, 300)}
    return t


def _check_lines(rec, checks, day, last_run):
    """Section 13's lines: every open task with its check, then what was closed since the last run with its reason."""
    lines = []
    opened = [t for t in _daily_open(rec) if str(t.get("id")) in checks]
    if opened:
        lines.append("Проверка прошлых дел по миру и записям жителей. Реши о каждом в `review` (оставить, с кем и на сколько, "
                     "или снять — с причиной); молча открытое не снимается:")
    for t in opened:
        c = checks[str(t["id"])]
        lines.append("%s «%s» (%s; %s): %s — %s%s%s" % (
            t["id"], t.get("title"), ", ".join(c["who"]) or "кто свободен",
            "срок вышел" if c["expired"] else "до дня %s" % t.get("until"),
            CHECK_WORDS.get(c["state"], c["state"]), c["why"], " — помочь: " + c["help"] if c["help"] else "",
            "" if c["age"] < 2 else "; висит %d-й день" % (c["age"] + 1)))
    gone = [t for t in rec.get("tasks") or [] if t.get("status") in ("done", "dropped") and isinstance(t.get("closed"), dict)
            and (t["closed"].get("d") == day or (last_run and t["closed"].get("run") == last_run))]
    for t in gone[:8]:
        cl = t["closed"]
        lines.append("%s «%s» — %s%s: %s" % (t["id"], t.get("title"), "сделано" if t["status"] == "done" else "снято",
                                             {"проверка": " (проверка)", "староста": " (тобой)", "место": " (уступило место)"}
                                             .get(cl.get("by"), ""), cl.get("why") or t.get("note") or ""))
    return lines


def _sign_met(lad, sid):
    """True / False / None: the ladder sign now (a gap gone from the count is met)."""
    if not lad:
        return None
    for r in list(lad.get("gaps") or []) + list(lad.get("signs") or []) + list(lad.get("season_wait") or []):
        if r.get("id") == sid:
            return r.get("met")
    return True


def review(data, vid, day, bots, lad=None, write=True, now=None, lv=None, block=None, view=None, names=None):
    """The check of the last tasks before a new list (check_tasks): closes the done ones and the wrong ones (their order
    gone) and those EXPIRED_GRACE days past their end that no run decided on — each with its reason; records each open
    task's check on it (write — saved). Returns (section 13's lines, the file's dict, {task id: check}). The rest — keep,
    help, drop — is the elder's answer («review») through apply()."""
    rec = eldertasks.load(data, vid)
    checks = check_tasks(data, vid, day, bots, now, lad, view, lv, block, rec, names)
    last = state(data, vid).get("lastRunId")
    for t in rec.get("tasks") or []:
        c = checks.get(str(t.get("id")))
        if c is None:
            continue
        _note_check(t, c, day)
        if c["state"] == "done":
            _close(t, "done", "сделано: " + c["why"], day, None, "проверка")
        elif c["state"] == "wrong":
            _close(t, "dropped", c["why"], day, None, "проверка")
        elif c["expired"] and day is not None and day - _int(t.get("until"), day, -10 ** 9, 10 ** 9) > EXPIRED_GRACE:
            _close(t, "dropped", "срок давно вышел — %s: %s" % (CHECK_WORDS.get(c["state"]), c["why"]), day, None, "проверка")
    if checks and write:
        eldertasks.save(data, vid, rec)
    return _check_lines(rec, checks, day, last), rec, checks


# ---- the digest ----

def _things(data, bot):
    """{code: n} the stores of the bot's place hold (the census), {} when unknown."""
    import stocks
    a = stocks.area(data, stocks.area_key(data, bot))
    return stocks._things(a, data) if a else {}


GROUPS = (("инструменты", items.alt(items.tools("spear", without=("wrench",)))),
          ("слитки и самородки", r"ingot|nugget|metalbit"), ("руда", r"^ore-|crystalizedore"),
          ("уголь", r"charcoal|^coal|coke"), ("глиняное", r"bowl|crock|jug|vessel|pot-|mold|crucible|clayplanter|shingle|brick"),
          ("ткань и кожа", r"leather|hide|linen|flax|cloth|twine|pelt"),
          # the raw stuff a task would send someone to dig or look for (26.11 «Проба» e9: «поищи на юге глину: без глины не
          # слепить котелок» with 175 clay in the stores — the digest named the clay ware, not the clay)
          ("сырьё", r"^clay-|^stick$|^drygrass$|^flint$|^stone-|^soil-|^cattailtops$|^papyrustops$|^sand-|^gravel-"))
FUEL_RX = r"firewood|^log-|peat|charcoal|^coal|coke"
# A task's «why» that sends a resident to get a raw thing the stores (by the census) hold plenty of is refused: (words of
# the thing, its codes, how many in the stores make it «plenty»)
STOCKED = (("глин", r"^clay-", 36, "глины"), ("палк|палок|хворост", r"^stick$", 24, "палок"),
           ("дров", r"^firewood", 32, "дров"), ("бр[её]в[её]н|бревн", r"^log-", 16, "брёвен"),
           ("кремн|кремен", r"^flint$", 8, "кремня"), ("сухой трав|сухую трав|сено", r"^drygrass$", 20, "сухой травы"))
GATHER_RX = re.compile(r"поищ|найд|наход|ищ[иу]|накопа|копа|набер|набра|собер|собра|добуд|добы|разведа|наруб|нарез|принес|нанос|"
                       r"налом", re.I)


def _census_things(data, bots):
    """{code: n} of the village's stores by the census (through any of its residents), {} when unknown."""
    for b in (bots or {}):
        try:
            got = _things(data, b)
        except Exception:      # noqa: BLE001
            got = {}
        if got:
            return got
    return {}


def stocked_why(things, why):
    """Words refusing a task whose why sends someone to get what the stores hold plenty of ({code: n} — the census), or
    None."""
    text = str(why or "").lower()
    if not things or not GATHER_RX.search(text):
        return None
    for word, rx, plenty, ru in STOCKED:
        if not re.search(word, text):
            continue
        n = sum(int(v or 0) for c, v in things.items() if re.search(rx, str(c).split(":")[-1]))
        if n >= plenty:
            return "на складах уже %d %s — добывать или искать не нужно, брать оттуда" % (n, ru)
    return None


def _group_counts(things, rx):
    import stocks
    rows = {}
    for code, n in things.items():
        c = stocks.short(code)
        if re.search(rx, c):
            rows[c] = rows.get(c, 0) + int(n)
    return ", ".join("%s %d" % kv for kv in sorted(rows.items(), key=lambda kv: -kv[1])[:6])


def _sec_village(ctx):
    v, view, day = ctx["v"], ctx["view"], ctx["day"]
    p = _read(os.path.join(ctx["data"], "admin-players.json"), {}) or {}
    stage = view.get("stage")
    out = ["Деревня «%s»%s%s." % (v.get("name"), "; цель: " + _cut(view.get("purpose") if not isinstance(view.get("purpose"), dict)
                                                                  else view["purpose"].get("text"), 120) if view.get("purpose") else "",
                                  "; стадия: %s" % _cut(stage if not isinstance(stage, dict) else stage.get("name") or stage, 60) if stage else ""),
           "%s%s; живут здесь %d: %s." % ("Игровой день %s" % day if day is not None else
                                          "Игровой день неизвестен (календаря сервера нет: сервер, видно, выключен)",
                                          (", дата: " + str(p["date"])) if p.get("date") and day is not None else "",
                                          len(ctx["bots"]), ", ".join(ctx["bots"].values()))]
    try:
        import worldfacts
        if worldfacts.peaceful(ctx["data"]):
            # 22.11.2026: the first live run wrote «не ходи к волку» into a why in a peaceful world
            out.append("Звери и чудища в этом мире первыми на жителей не нападают (только в ответ на удар).")
    except Exception:      # noqa: BLE001
        pass
    return out


def _sec_ladder(ctx):
    lad = ctx["lad"]
    if not lad:
        return []
    out = []
    if lad.get("line"):
        out.append(_cut(lad["line"], 320))
    else:
        out.append("Ступень: %s (%s из %s)." % (lad.get("name") or "начало пути", int(lad.get("index", -1)) + 1, lad.get("of")))
    gaps = [r.get("text") for r in lad.get("gaps") or [] if r.get("met") is False]
    if gaps:
        out.append("Упущено: " + "; ".join(_cut(g, 70) for g in gaps[:6]))
    nxt = lad.get("next") or {}
    front = [("%s%s" % (r.get("text"), " (есть)" if r.get("met") is True else " (не знаю)" if r.get("met") is None else ""))
             for r in lad.get("signs") or []]
    if front:
        out.append("Следующая ступень «%s»: %s" % (nxt.get("name"), "; ".join(_cut(f, 70) for f in front[:8])))
    if ctx["notes"]:
        out.append("Не назначить сейчас: " + "; ".join(_cut(n, 80) for n in ctx["notes"][:6]))
    return out


def _sec_food(ctx):
    out = []
    fb = (ctx["view"].get("done") or {}).get("food-budget")
    if isinstance(fb, dict):
        line = "Еды на %s дн. (%s жителей, ~%s сытости в день каждому)" % (fb.get("days"), fb.get("residents"), fb.get("daily"))
        w = fb.get("winter")
        if isinstance(w, dict):
            line += "; к зиме нужно %s порций, есть %s, не хватает %s; до зимы %s дн." % (
                w.get("need"), w.get("have"), w.get("short"), w.get("toWinter"))
        out.append(line + "; сосчитано %s назад." % _mins(fb.get("at"), ctx["now"]))
    things = ctx["things"]()
    if things:
        fuel = _group_counts(things, FUEL_RX)
        out.append("Топливо на складах: " + (fuel or "нет"))
    return out


def _sec_stocks(ctx):
    things = ctx["things"]()
    if not things:
        return []
    out = []
    for word, rx in GROUPS:
        got = _group_counts(things, rx)
        out.append("%s: %s" % (word, got or "нет"))
    import stocks
    b = stocks.brief(ctx["data"], ctx["any"])
    if b:
        out.append("Всё по группам: " + _cut(b, 700))
    return out


def _sec_board(ctx):
    import village
    view, now, last = ctx["view"], ctx["now"], ctx["lastT"]
    out = []
    ps = view.get("projects") or []
    for st in ("idea", "design", "gather", "build"):
        rows = [p for p in ps if p.get("state") == st]
        if rows:
            out.append("Заказы — %s (%d): %s" % (village.PROJECT_RU.get(st, st), len(rows), "; ".join(
                "%s «%s»%s, срочность %s, %s в этом состоянии%s" % (
                    p["id"], _cut(p.get("title") or p.get("kind"), 40),
                    " строит " + str(p.get("builderName") or p.get("builder")) if p.get("builder") is not None else "",
                    p.get("prio", 3), _mins(p.get("tstate") or p.get("t"), now), " — " + _cut(p["note"], 60) if p.get("note") else "")
                for p in rows[:5])))
    closed = [p for p in ps if p.get("state") in ("done", "dropped") and float(p.get("tdone") or 0) >= last]
    if closed:
        out.append("Закрыто с прошлого раза: " + "; ".join("%s «%s» — %s%s" % (
            p["id"], _cut(p.get("title"), 40), village.PROJECT_RU.get(p["state"]), " (" + _cut(p["note"], 60) + ")" if p.get("note") else "")
            for p in closed[:5]))
    needs = [n for n in view.get("needs") or [] if not n.get("done")]
    if needs:
        out.append("Записанные нужды (%d): %s" % (len(needs), "; ".join(
            "«%s» от %s, %s" % (_cut(n.get("what"), 60), n.get("by"), _mins(n.get("at"), now)) for n in needs[:5])))
    wants = view.get("wants") or []
    if wants:
        out.append("Просьбы жителей (%d): %s" % (len(wants), "; ".join(
            "%s просит %s ×%s%s, %s" % (w.get("name"), w.get("item"), w.get("n"), " — " + _cut(w["why"], 50) if w.get("why") else "",
                                       _mins(w.get("at"), now)) for w in wants[:5])))
    tg = view.get("targets") or {}
    if tg:
        out.append("Запасы, которые копим: " + "; ".join("%s до %s" % (k, (t or {}).get("n") if isinstance(t, dict) else t)
                                                         for k, t in list(tg.items())[:6]))
    return out


# What players asked of the residents (22.11.2026: житель откладывал дело деревни до слова отсутствующего старосты — a
# player's «build one big store» got «скажу старосте», and nothing was ordered: the elder reads such requests here).
ASKS_MOST, ASK_CUT, ANSWER_CUT, PROMISES_MOST = 5, 180, 120, 4
ANSWER_WIN = 300            # seconds after a player's line a resident's say to that player counts as its answer
ASKS_DAYS_MOST, ASKS_DAYS_NEW = 2, 1    # game days read back: since the last run at most / when no run is known
EVENTS_TAIL = 600000        # bytes of a resident's events read
NOT_PLAYERS = ("смотритель", "архитектор", "сервер", "server", "system", "система")


def _tail_jsonl(path, size=EVENTS_TAIL):
    return jsonio.tail(path, size=size, kind=dict)


def _game_day_sec(data):
    p = _read(os.path.join(data, "admin-players.json"), {}) or {}
    speed = _fnum((p.get("cal") or {}).get("speed"))
    return 86400.0 / speed if speed and speed > 0 else 2880.0


def _is_player(name, residents):
    n = str(name or "").strip()
    return bool(n) and not n.startswith("[") and n.casefold() not in residents and n.casefold() not in NOT_PLAYERS


def _came_of(data, vid, view, bid, since):
    """What the files show the resident started after `since`: a drawing asked, a building ordered, a need written."""
    import village_architect as va
    out = []
    for r in va.requests(data, vid):
        if str(r.get("by")) == str(bid) and (_fnum(r.get("t")) or 0) >= since:
            out.append("заказал(а) чертёж «%s»" % _cut(r.get("text"), 60))
    for p in view.get("projects") or []:
        if str(p.get("for")) == str(bid) and (_fnum(p.get("t")) or 0) >= since:
            out.append("заказал(а) постройку «%s»" % _cut(p.get("title") or p.get("kind"), 50))
    for n in view.get("needs") or []:
        if str(n.get("bot")) == str(bid) and (_fnum(n.get("at")) or 0) >= since:
            out.append("записал(а) на доску «%s»" % _cut(n.get("what"), 60))
    return out


def _sec_asks(ctx):
    """Players' lines to this village's residents since the last run (said to one, or near one who answered), with the
    answer and what came of it; the residents' kept promises to players."""
    import goals
    import village
    data, vid, now, view = ctx["data"], ctx["vid"], ctx["now"], ctx["view"]
    entries, _ = _bots(data)
    residents = {str(e.get("name")).strip().casefold() for e in entries.values() if e.get("name")}
    elders = {n.casefold() for n in village.player_elders(ctx["board"], vid)}
    day = _game_day_sec(data)
    last = ctx["lastT"]
    last_day = (ctx.get("st") or {}).get("lastDay")
    if last and isinstance(last_day, (int, float)) and isinstance(ctx.get("day"), (int, float)) \
            and 0 <= ctx["day"] - last_day <= ASKS_DAYS_MOST:
        since = last        # (by the game's calendar, not the wall clock: hours with the server off are no game time)
    else:
        since = max(last, now - ASKS_DAYS_MOST * day) if last else now - ASKS_DAYS_NEW * day
    lines, says = {}, {}
    for k, name in ctx["bots"].items():
        rel = (entries.get(k) or {}).get("events") or "claudebots/%s/events.jsonl" % k
        rows = _tail_jsonl(os.path.join(data, *str(rel).split("/")))
        says[k] = [r for r in rows if r.get("type") in ("say", "tell") and (_fnum(r.get("t")) or 0) >= since]
        for e in rows:
            t = _fnum(e.get("t")) or 0
            if e.get("type") != "chat" or e.get("fromBot") or t < since or not _is_player(e.get("from"), residents):
                continue
            key = e.get("line") or "%s|%s|%s" % (round(t), e.get("from"), e.get("text"))
            got = lines.setdefault(key, {"t": t, "from": str(e.get("from")), "text": str(e.get("text") or ""), "to": [],
                                         "heard": []})
            got["heard"].append(k)
            if e.get("toBot") and e.get("why") != "group":
                got["to"].append(k)

    def answer(k, row):
        who = row["from"].casefold()
        later = [x["t"] for x in lines.values() if x is not row and x["from"].casefold() == who and k in x["heard"]
                 and row["t"] < x["t"]]
        until = min([row["t"] + ANSWER_WIN] + later)
        for s in says.get(k) or []:
            st = _fnum(s.get("t")) or 0
            if row["t"] < st <= until and str(s.get("re") or s.get("to") or "").casefold().lstrip("@") == who:
                return s
        return None
    out = []
    for row in sorted(lines.values(), key=lambda r: -r["t"]):
        ans = {k: answer(k, row) for k in row["heard"]}
        whom = row["to"] or [k for k, a in ans.items() if a]
        if not whom:
            continue                    # (heard by chance, said to nobody here, and nobody answered)
        k = next((x for x in whom if ans.get(x)), whom[0])
        a = ans.get(k)
        came = []
        for x in whom:
            came += _came_of(data, vid, view, x, row["t"])
        out.append("%s%s → %s, %s назад: «%s»%s — %s." % (
            row["from"], " (староста-игрок)" if row["from"].casefold() in elders else "",
            ", ".join(ctx["bots"].get(x, x) for x in whom), _mins(row["t"], now),
            _cut(row["text"], ASK_CUT), "; ответ %s: «%s»" % (ctx["bots"].get(k, k), _cut(a.get("text"), ANSWER_CUT)) if a else
            "; ответа нет", "; ".join(came) if came else "ничего не начато"))
        if len(out) >= ASKS_MOST:
            break
    promises = []
    for k, name in ctx["bots"].items():
        try:
            rows = goals.later(data, k, now)
        except Exception:      # noqa: BLE001
            rows = []
        for r in rows:
            if _is_player(r.get("for"), residents):
                promises.append("%s в «потом»: %s" % (name, _cut(goals.item_words(r), 120)))
        todo = _read(os.path.join(data, "claudebots", str(k), "brain", "todo.json"), []) or []
        for it in todo if isinstance(todo, list) else []:
            if isinstance(it, dict) and _is_player(it.get("for"), residents) \
                    and now - (_fnum(it.get("t")) or 0) <= village.TODO_TTL:
                promises.append("%s обещал(а) %s: %s" % (name, it.get("for"), _cut(it.get("text"), 120)))
    if promises:
        out.append("Обещания жителей игрокам: " + "; ".join(promises[:PROMISES_MOST]))
    return out


def _sec_architect(ctx):
    import village
    import village_architect as va
    data, vid, now, last = ctx["data"], ctx["vid"], ctx["now"], ctx["lastT"]
    on = village.agent_on(data, vid, "architect")
    out = ["Архитектор деревни %s." % ("работает" if on else "выключен — заявки ему не принимаются")]
    reqs = va.requests(data, vid)
    open_ = [r for r in reqs if r.get("state") in ("queued", "working", "ask", "proposed", "accepting")]
    if open_:
        out.append("Заявки в работе: " + "; ".join("«%s» — %s" % (_cut(r.get("text"), 50), r.get("state")) for r in open_[:5]))
    failed = [r for r in reqs if r.get("state") == "failed" and float(r.get("tUpd") or r.get("t") or 0) >= last]
    if failed:
        out.append("Не вышло: " + "; ".join("«%s» — %s" % (_cut(r.get("text"), 40), _cut(r.get("error"), 80)) for r in failed[:3]))
    given = [r for r in reqs if r.get("state") in ("done", "accepted") and float(r.get("tUpd") or 0) >= last]
    if given:
        out.append("Нарисовал с прошлого раза: " + "; ".join("«%s» → заказ %s" % (_cut(r.get("text"), 40), r.get("projectId"))
                                                             for r in given[:3]))
    cap = int(va.config(data, vid).get("dailyCap") or va.DAILY_CAP)
    used = len([r for r in reqs if str(r.get("by") or "").isdigit() and now - float(r.get("t") or 0) < 86400])
    out.append("Заявок жителей за сутки %d из %d." % (used, cap))
    lay = va.layout(data, vid)
    plots = lay.get("plots") or []
    if plots:
        by = {}
        for p in plots:
            by.setdefault(p.get("state") or "?", []).append(str(p.get("for") or p.get("use") or p.get("id")))
        out.append("Разметка: улиц %d; участки — %s." % (len(lay.get("streets") or []), "; ".join(
            "%s %d (%s)" % ({"free": "свободно", "taken": "занято", "built": "построено"}.get(k, k), len(v), _cut(", ".join(v[:4]), 60))
            for k, v in by.items())))
    gp = _read(os.path.join(data, "claudebots", "genplan.json"), {}) or {}
    objs = [o for o in gp.get("objects") or [] if isinstance(o, dict) and str(o.get("village", o.get("place", vid))) == str(vid)]
    if objs:
        by = {}
        for o in objs:
            k = "%s/%s" % (o.get("kind") or o.get("type") or "?", o.get("state") or o.get("status") or "")
            by[k] = by.get(k, 0) + 1
        out.append("Генплан: " + ", ".join("%s ×%d" % kv for kv in sorted(by.items())[:8]))
    return out


def _sec_built(ctx):
    import village
    data, vid, view, b = ctx["data"], ctx["vid"], ctx["view"], ctx["board"]
    out = []
    boxes = _read(os.path.join(data, "claudebots", "buildings.json"), {}) or {}
    boxes = boxes.get("boxes", []) if isinstance(boxes, dict) else boxes or []
    mine = [x for x in boxes if isinstance(x, dict) and str(x.get("village")) == str(vid)]
    if mine:
        by = {}
        for x in mine:
            k = str(x.get("kind") or x.get("plan") or "?")
            by[k] = by.get(k, 0) + 1
        out.append("Постройки (%d): %s" % (len(mine), ", ".join("%s ×%d" % kv for kv in sorted(by.items())[:10])))
    homes = [ctx["bots"][k] for k in ctx["bots"] if (b["members"].get(k) or {}).get("home")]
    without = [ctx["bots"][k] for k in ctx["bots"] if not (b["members"].get(k) or {}).get("home")]
    out.append("Дома есть у: %s; без дома: %s." % (", ".join(homes) or "никого", ", ".join(without) or "никого"))
    stores = view.get("stores") or []
    if stores:
        out.append("Склады на доске: %d%s." % (len(stores), " — места мало" if view.get("storesFull") else ""))
    try:
        import facilities
        line = facilities.brief(data, ctx["any"])
        if line and "ещё нет памяти" not in line:
            out.append(_cut(line.split("\n")[0], 400))
    except Exception:      # noqa: BLE001
        pass
    import zones
    zs = [z for z in (zones.registry(data).get("zones") or {}).values() if isinstance(z, dict) and str(z.get("place")) == str(vid)]
    if zs:
        by = {}
        for z in zs:
            k = zones.KINDS.get(z.get("kind"), (z.get("kind"),))[0]
            by[k] = by.get(k, 0) + 1
        out.append("Зоны: " + ", ".join("%s ×%d" % kv for kv in sorted(by.items())))
    pits = (_read(os.path.join(data, "claudebots", "charpits.json"), {}) or {}).get("pits") or []
    pits = [p for p in pits if isinstance(p, dict) and str(p.get("village")) == str(vid)]
    if pits:
        out.append("Большие угольные ямы: " + "; ".join("%s %s" % (p.get("id"), p.get("state") or "") for p in pits[:4]))
    half = []
    for k in ctx["bots"]:
        for it in (_read(os.path.join(data, "claudebots", str(k), "brain", "halfbuilt.json"), {}) or {}).get("items") or []:
            if isinstance(it, dict):
                half.append("%s (%s)" % (_cut(it.get("name") or it.get("title"), 30), ctx["bots"][k]))
    if half:
        out.append("Недострои: " + "; ".join(half[:5]))
    import levelwork
    jobs = levelwork.jobs(data, vid, live=True)
    if jobs:
        out.append("Выравнивание земли: " + "; ".join("№%s %s" % (j.get("n"), j.get("state")) for j in jobs[:3]))
    return out


def _sec_works(ctx):
    import parked
    import works
    data = ctx["data"]
    out = []
    ws = [works.line(w) for w in works.of_village(data, ctx["any"])]
    ws = [w for w in ws if w]
    if ws:
        out.append("Печи и ямы: " + "; ".join(_cut(re.sub(r";.*$", "", w), 90) for w in ws[:5]))
    pk = []
    for k, name in ctx["bots"].items():
        for g in parked.rows(data, k):
            pk.append("%s ждёт: %s" % (name, _cut(parked.goal_words(g), 60)))
    if pk:
        out.append("Отложенные цели: " + "; ".join(pk[:5]))
    return out


def _sec_farm(ctx):
    import zones
    data, vid = ctx["data"], ctx["vid"]
    out = []
    zs = [z for z in (zones.registry(data).get("zones") or {}).values() if isinstance(z, dict) and str(z.get("place")) == str(vid)]
    for z in zs:
        k = z.get("kind")
        if k in ("garden", "reeds", "husbandry"):
            line = "%s «%s»" % (zones.KINDS[k][0], _cut(z.get("name"), 30))
            try:
                import zonefarm
                s = zonefarm.summary(data, z)
                if s.get("current") or s.get("job"):
                    line += ": %s" % _cut("%s %s" % (s.get("current") or "", s.get("job") or ""), 80)
            except Exception:      # noqa: BLE001
                pass
            out.append(line)
        elif k == "orchard":
            try:
                import orchardwork
                out.append(_cut(orchardwork.summary(data, z), 160))
            except Exception:      # noqa: BLE001
                out.append("сад «%s»" % _cut(z.get("name"), 30))
    plots = ctx["view"].get("plots") or []
    if plots:
        out.append("Участков на доске: %d." % len(plots))
    try:
        import bushes
        s = bushes.summary(bushes.load(data))
        if s and "в памяти жителей нет" not in s:
            out.append(_cut(s.split("\n")[0], 200))
    except Exception:      # noqa: BLE001
        pass
    return out[:8]


def _sec_people(ctx):
    import aims
    import dayplan
    import inclines
    import occupation
    import traits
    data, now, last = ctx["data"], ctx["now"], ctx["lastT"]
    out, idle = [], []
    for k, name in ctx["bots"].items():
        parts = []
        try:
            tr = traits.load(data, k) or {}
            if tr.get("traits"):
                parts.append("нрав: " + ", ".join(traits.word(t, tr.get("female")) for t in tr["traits"][:3]))
        except Exception:      # noqa: BLE001
            pass
        try:
            parts.append(inclines.words(data, k, 3))
        except Exception:      # noqa: BLE001
            pass
        rows = [r for r in occupation.recent_history(data, k, 60)
                if not isinstance(r.get("ended"), (int, float)) or r["ended"] >= last]
        if rows:
            done = [r for r in rows if r.get("status") == "done"]
            bad = [r for r in rows if r.get("status") in ("failed", "stopped")]
            whats = {}
            for r in rows:
                whats[r.get("what")] = whats.get(r.get("what"), 0) + 1
            main = max(whats.items(), key=lambda kv: kv[1])[0]
            line = "занятий %d (сделано %d, не вышло %d), больше всего — %s" % (len(rows), len(done), len(bad), main)
            if bad:
                line += "; не вышло из-за: " + _cut(bad[-1].get("result") or bad[-1].get("why"), 70)
            parts.append(line)
        else:
            parts.append("занятий с прошлого раза нет")
        try:
            pl = dayplan.today(data, k)
            if pl:
                parts.append("план: " + _cut("; ".join(it.get("text", "") for it in pl.get("items") or [] if not it.get("done")), 90))
        except Exception:      # noqa: BLE001
            pass
        try:
            a = aims.active(data, k)
            if a:
                parts.append("стремится: " + ", ".join(_cut(x.get("words"), 30) for x in a[:2]))
        except Exception:      # noqa: BLE001
            pass
        st = (_read(os.path.join(data, "claudebots", str(k), "state.json"), {}) or {}).get("bot") or {}
        trouble = []
        if st.get("hp") is not None and st.get("hpMax") and st["hp"] < 0.5 * st["hpMax"]:
            trouble.append("ранен(а): здоровье %s из %s" % (st["hp"], st["hpMax"]))
        if st.get("sat") is not None and st.get("satMax") and st["sat"] < 0.25 * st["satMax"]:
            trouble.append("голоден(на)")
        if trouble:
            parts.append(", ".join(trouble))
        none = [r for r in _jsonl(os.path.join(data, "claudebots", str(k), "brain", "work.jsonl"), 200)
                if r.get("kind") == "none" and float(r.get("t") or 0) >= last]
        idle.append((len(none), name))
        out.append("%s: %s." % (name, "; ".join(p for p in parts if p)))
    idle.sort(reverse=True)
    if idle and idle[0][0]:
        out.append("Чаще всех без дела: %s (%d раз)." % (idle[0][1], idle[0][0]))
    try:
        import permadeath
        gone = [d for d in permadeath.dead_entries(data) if str(d.get("id")) in [str(x) for x in ctx["st"].get("members") or []]]
        if gone:
            out.append("Погибли с прошлого раза: " + ", ".join(str(d.get("name") or d.get("id")) for d in gone))
    except Exception:      # noqa: BLE001
        pass
    return out


def _sec_stuck(ctx):
    import booking
    data, vid, last = ctx["data"], ctx["vid"], ctx["lastT"]
    out = []
    rows = ((_read(os.path.join(data, "claudebots", "stalls.json"), {}) or {}).get("villages") or {}).get(str(vid)) or []
    for r in rows[:5]:
        out.append("Застряло: %s (%s; %s дн.; %s)" % (_cut(r.get("text"), 90), ", ".join(ctx["bots"].get(str(w), str(w)) for w in r.get("who") or []),
                                                    r.get("days"), _cut(r.get("last"), 60)))
    fails = []
    for key, r in booking.rows(data, "fail:").items():
        scope = key.split(":")[1] if key.count(":") >= 2 else ""
        if scope == "v%s" % vid or scope[1:] in ctx["bots"]:
            what = key.split(":", 2)[-1]
            lid = ctx["need2lid"].get(what)
            fails.append("%s — %s" % (_cut(r.get("for") or what, 40), "см. %s" % lid if lid else _cut(r.get("why"), BLOCK_CUT)))
    if fails:
        out.append("Не вышло недавно (%d): %s" % (len(fails), "; ".join(fails[:5])))
    why, seen_l = {}, {}
    for _, head, w in ctx["parts"]:
        lid = ctx["head2lid"].get(head)
        if lid:
            seen_l[lid] = seen_l.get(lid, 0) + 1
            continue
        w = _cut("%s — %s" % (head, w) if head else w, BLOCK_CUT)
        why[w] = why.get(w, 0) + 1
    if why or seen_l:
        out.append("Почему без дела за день: " + "; ".join(
            ["%s (×%d)" % kv for kv in sorted(why.items(), key=lambda kv: -kv[1])[:3]] +
            ["см. %s (×%d)" % kv for kv in sorted(seen_l.items(), key=lambda kv: -kv[1])[:3]]))
    names = [n for n in ctx["bots"].values() if n]
    ov = [e for e in _jsonl(os.path.join(data, "claudebots", "overseer", "log.jsonl"), 60)
          if float(e.get("t") or 0) >= last and e.get("summary") and any(n in str(e.get("summary")) for n in names)]
    if ov:
        out.append("Замечено со стороны: " + " | ".join(_cut(e["summary"], 140) for e in ov[-2:]))
    q = [e for e in _jsonl(os.path.join(data, "claudebots", "overseer", "engineer.jsonl"))
         if e.get("state") != "resolved" and any(str(b) in names or str(b) in ctx["bots"] for b in e.get("bots") or [])]
    if q:
        out.append("Поломки в очереди на починку: " + "; ".join("%s (%s)" % (_cut(e.get("title"), 70), e.get("state") or "open")
                                                                for e in q[:3]))
    return out


def _sec_elder(ctx):
    import errands
    import village
    b, vid = ctx["board"], ctx["vid"]
    out = []
    pe = village.player_elders(b, vid)
    if pe:
        out.append("Староста-игрок: %s (его поручения — уже взятая работа, не переназначать)." % ", ".join(pe))
    ws = village.elder_words(ctx["v"])
    if ws:
        out.append("Его слова деревне (%d): %s" % (len(ws), "; ".join(_cut(w.get("text") if isinstance(w, dict) else w, 70)
                                                                     for w in ws[-3:])))
    for k, name in ctx["bots"].items():
        line = errands.line(ctx["data"], k)
        if line:
            out.append("%s: %s" % (name, _cut(line, 160)))
    return out


def _sec_feedback(ctx):
    out = list(ctx["feedback"])
    mine = [t for t in eldertasks.load(ctx["data"], ctx["vid"]).get("tasks") or []
            if t.get("by") == CHAT_BY and t.get("status", "open") == "open"]
    if mine:
        out.append("Дела от админа (из разговора с ним) — держатся сами, не заменяй и не повторяй: " + "; ".join(
            "%s «%s»" % (t.get("id"), _cut(t.get("title"), 50)) for t in mine[:5]))
    duty = [t for t in eldertasks.load(ctx["data"], ctx["vid"]).get("tasks") or []
            if t.get("by") == DUTY_BAGS and t.get("status", "open") == "open"]
    if duty:
        out.append("Сумки за спину (твоя постоянная забота, ведётся сама: сумки полны, за спиной ничего) — не повторяй: " +
                   "; ".join("%s «%s» — %s" % (t.get("id"), _cut(t.get("title"), 50), ", ".join(
                       ctx["bots"].get(str(w), str(w)) for w in t.get("who") or [])) for t in duty[:2]))
    arms = [t for t in eldertasks.load(ctx["data"], ctx["vid"]).get("tasks") or []
            if t.get("by") == DUTY_ARMS and t.get("status", "open") == "open"]
    if arms:
        out.append("Оружие с собой (твоя постоянная забота, ведётся сама: у кого нет копья — взять со склада или сделать) — "
                   "не повторяй: " + "; ".join("%s «%s» — %s" % (t.get("id"), _cut(t.get("title"), 50), ", ".join(
                       ctx["bots"].get(str(w), str(w)) for w in t.get("who") or [])) for t in arms[:2]))
    room = [t for t in eldertasks.load(ctx["data"], ctx["vid"]).get("tasks") or []
            if t.get("by") == DUTY_STORE and t.get("status", "open") == "open"]
    if room:
        out.append("Склад и место (твоя постоянная забота, ведётся сама: сумки полны или на складах нет места) — не "
                   "повторяй: " + "; ".join("%s «%s» — %s" % (t.get("id"), _cut(t.get("title"), 50), ", ".join(
                       ctx["bots"].get(str(w), str(w)) for w in t.get("who") or []) or "кто свободен") for t in room[:2]))
    pp = eldertasks.postponed(ctx["data"], ctx["vid"], ctx["day"])
    if pp:
        out.append("Отложено: " + "; ".join("%s — %s" % kv for kv in pp.items()))
    return out or ["Прошлых дел нет (первый раз)."]


def _room(data, vid, bots=None, now=None):
    """storeduty.measure of the village, None when unknown (27.11.2026: room in the bags and the stores comes first)."""
    try:
        import storeduty
        return storeduty.measure(data, vid, bots, now)
    except Exception:      # noqa: BLE001
        return None


def _sec_room(ctx):
    """«Главное сейчас: место» — the bags full or the stores short of room: the numbers, what the village can make for
    room, the duty's open tasks; nothing when the room is fine (storeduty.lines)."""
    import storeduty
    return storeduty.lines(_room(ctx["data"], ctx["vid"], ctx["bots"], ctx["now"]), eldertasks.load(ctx["data"], ctx["vid"]),
                           ctx["bots"])


def _sec_levers(ctx):
    return list(ctx["lever_lines"])


def _sec_vision(ctx):
    """The admin's standing wish for the whole village (22.11.2026: окно разговора со старостой)."""
    vis = vision(ctx["data"], ctx["vid"])
    if not vis or not vis.get("text"):
        return []
    return [_cut(vis["text"], VISION_MAX) + (" (к замыслу приложены картинки-образцы: %d)" % len(vis.get("images") or [])
                                             if vis.get("images") else "")]


# (number, title, builder, cut rank — the lower is dropped first when the digest is too long; None — never dropped)
# («» — no number: the section opens the digest when it has anything to say)
SECTIONS = (("", "Главное сейчас: место", _sec_room, None),
            (0, "Замысел деревни (наказ админа)", _sec_vision, None),
            (1, "Деревня и время", _sec_village, None), (2, "Лестница к стали", _sec_ladder, None),
            (3, "Еда и зима", _sec_food, 10), (4, "Запасы для следующего шага", _sec_stocks, 5),
            (5, "Доска заказов", _sec_board, 7), ("5а", "Просьбы игроков к жителям", _sec_asks, 8),
            (6, "Архитектор и разметка", _sec_architect, 3),
            (7, "Что построено", _sec_built, 2), (8, "Печи, ямы, отложенное", _sec_works, 4),
            (9, "Огород, сад, скот", _sec_farm, 1), (10, "Люди", _sec_people, 9),
            (11, "Застряло и не выходит", _sec_stuck, 6), (12, "Староста-игрок и поручения игроков", _sec_elder, 4),
            (13, "Прошлые дела: что с ними стало", _sec_feedback, None), (14, "Рычаги — что можно назначить", _sec_levers, None))


def signature(lad, rec, stalls):
    """A hash of the ladder's state, the tasks' statuses and the stuck list: the same — nothing changed."""
    key = {"step": (lad or {}).get("step"), "gaps": sorted(r.get("id") for r in (lad or {}).get("gaps") or []),
           "signs": sorted((r.get("id"), r.get("met")) for r in (lad or {}).get("signs") or []),
           "tasks": sorted((t.get("id"), t.get("status")) for t in (rec or {}).get("tasks") or []),
           "stalls": sorted(str(r.get("text")) for r in stalls or [])}
    return hashlib.sha1(json.dumps(key, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def digest(data, vid, now=None, write=False):
    """(text, levers) of the village now — the digest on its own (the admin's chat with the elder reuses it)."""
    text, lv, _ = build(data, vid, now, write)
    return text, lv


def build(data, vid, now=None, write=True):
    """(text, levers, info {skipped, cut, sig, day, bots, feedback}) of the village now. write — the review's closures saved."""
    import ladder
    import village
    now = time.time() if now is None else now
    b = village.load(data)
    v = village.village_of(b, vid)
    if v is None:
        raise ValueError("нет деревни %s" % vid)
    view = village.view(b, place=vid)
    bots = living(data, vid, b)
    day, _, _ = clock(data, now)         # (None when the game's calendar is unknown: no real-date fallback here)
    st = state(data, vid)
    lad = ladder.read(data, vid)
    try:
        offer = offers(data, bots, now)
    except Exception:      # noqa: BLE001 — not known: the needs listed by name
        offer = None
    lever_lines, lv, notes = levers(data, vid, lad, view, offer=offer)
    nparts, block = [], {}
    try:
        nparts = none_parts(data, bots, now)
        block = blockers(data, vid, bots, lv, now, nparts)
    except Exception:      # noqa: BLE001 — no blockers known: the levers as they are
        block = {}
    if block:
        lever_lines, lv2, _ = levers(data, vid, lad, view, block, offer=offer)
        for lid, bk in block.items():
            lv[lid]["blocked"] = bk
        for lid, x in lv2.items():
            if lid in lv and x.get("offer"):
                lv[lid]["offer"] = x["offer"]
    names = {str(k): m.get("name") for k, m in (b.get("members") or {}).items() if isinstance(m, dict) and m.get("name")}
    feedback, rec, checks = review(data, vid, day, bots, lad, write=write, now=now, lv=lv, block=block, view=view, names=names)
    cache = {}

    def things():
        if "t" not in cache:
            try:
                cache["t"] = _things(data, next(iter(bots))) if bots else {}
            except Exception:      # noqa: BLE001
                cache["t"] = {}
        return cache["t"]
    ctx = {"data": data, "vid": vid, "v": v, "view": view, "board": b, "bots": bots, "day": day, "now": now, "st": st,
           "lastT": _fnum(st.get("lastRun") or 0) or 0.0, "lad": lad, "notes": notes, "lever_lines": lever_lines,
           "feedback": feedback, "things": things, "any": next(iter(bots), None), "parts": nparts,
           "head2lid": {_head(x.get("key"), x.get("arg")): k for k, x in lv.items() if k in block},
           "need2lid": {str(x.get("need")): k for k, x in lv.items() if k in block and x.get("need")}}
    parts, skipped = [], []
    for num, title, fn, rank in SECTIONS:
        try:
            lines = [l for l in (fn(ctx) or []) if l]
        except Exception as ex:      # noqa: BLE001 — one broken source never kills the digest
            skipped.append({"section": num, "why": "%s: %s" % (type(ex).__name__, _cut(ex, 120))})
            continue
        if not lines:
            skipped.append({"section": num, "why": "пусто"})
            continue
        head = "## %s. %s" % (num, title) if num != "" else "## %s" % title
        parts.append([num, title, rank, "%s\n%s" % (head, "\n".join(lines))])
    cut = []
    # («Главное сейчас: место» comes on top of the digest's measure, not in place of its other sections — 27.11.2026: its
    # 1.6 thousand characters pushed five sections out of «Проба»'s digest)
    most = DIGEST_MAX + sum(len(p[3]) + 2 for p in parts if p[0] == "")

    def total():
        return sum(len(p[3]) + 2 for p in parts)
    while total() > most:
        droppable = [p for p in parts if p[2] is not None]
        if not droppable:
            break
        worst = min(droppable, key=lambda p: p[2])
        parts.remove(worst)
        cut.append(worst[0])
    text = "\n\n".join(p[3] for p in parts)
    if len(text) > most:                        # (the undroppable alone too long: cut, the levers kept whole at the end)
        lev = next((p[3] for p in parts if p[0] == 14), "")
        head = "\n\n".join(p[3] for p in parts if p[0] != 14)
        text = head[:max(0, most - len(lev) - 4)] + "…\n\n" + lev
    stalls = ((_read(os.path.join(data, "claudebots", "stalls.json"), {}) or {}).get("villages") or {}).get(str(vid)) or []
    info = {"skipped": skipped, "cut": cut, "sig": signature(lad, rec, stalls), "day": day, "bots": bots, "feedback": feedback,
            "step": lad.get("step") if lad else None, "checks": checks}
    return text, lv, info


# ---- the answer, through the white list ----

def _days(x, default):
    return _int(x, default, 1, DAYS_MOST)


def _prio(x, lo=1, hi=3, default=2):
    return _int(x, default, lo, hi)


def _dicts(answer, key, notes):
    """answer[key] as a list of dicts; anything else — empty, with a note (22.11.2026: a malformed answer never crashes)."""
    val = answer.get(key)
    if val is None:
        return []
    if not isinstance(val, list):
        notes.append({"what": key, "why": "не список (%s)" % type(val).__name__})
        return []
    out = [x for x in val if isinstance(x, dict)]
    if len(out) != len(val):
        notes.append({"what": key, "why": "не объекты: %d" % (len(val) - len(out))})
    return out


def _who(names, bots):
    """(ids, unknown names): names matched to the living residents, case-insensitive."""
    by = {_norm(n): k for k, n in bots.items()}
    ids, unknown = [], []
    for n in names if isinstance(names, list) else ([names] if names else []):
        k = by.get(_norm(n)) or (str(n) if str(n) in bots else None)
        if k:
            if k not in ids:
                ids.append(k)
        else:
            unknown.append(_cut(n, 30))
    return ids, unknown


def _text_ok(text, what):
    w = bad_words(text)
    return None if not w else "%s: служебное слово «%s»" % (what, w)


def _decisions(answer, rec, bots, dropped):
    """{task id: {do: keep|drop, who, days, why}} of the answer's «review» — the elder's word on each open task of the last
    runs: keep it (others to help — who, more days, a new why for the resident) or drop it with its reason."""
    open_ids = {str(t["id"]) for t in _daily_open(rec)}
    out = {}
    for r in _dicts(answer, "review", dropped):
        tid = str(r.get("task") or r.get("id") or "").strip()
        do = str(r.get("do") or r.get("verdict") or "keep").strip().lower()
        do = {"оставить": "keep", "помочь": "keep", "help": "keep", "снять": "drop", "replace": "drop"}.get(do, do)
        if tid not in open_ids:
            dropped.append({"what": "проверка %s" % (tid or "?"), "why": "нет такого открытого дела"})
            continue
        if do not in ("keep", "drop"):
            dropped.append({"what": "проверка %s" % tid, "why": "не понять, оставить или снять: %s" % _cut(do, 20)})
            continue
        why = _sentence(r.get("why"))
        if do == "drop":
            if not why:
                dropped.append({"what": "снять %s" % tid, "why": "снять можно только с причиной — оставлено"})
                continue
            out[tid] = {"do": "drop", "why": why}
            continue
        d = {"do": "keep"}
        if r.get("who") is not None:
            ids, unknown = _who(r.get("who"), bots)
            if unknown:
                dropped.append({"what": "оставить %s" % tid, "why": "нет таких жителей: %s" % ", ".join(unknown)})
            if ids or not unknown:
                d["who"] = ids
        if r.get("days") is not None:
            d["days"] = _days(r.get("days"), DAYS_DEFAULT)
        if why:
            bad = _text_ok(why, "зачем")
            if bad:
                dropped.append({"what": "оставить %s" % tid, "why": bad})
            else:
                d["why"] = why
        out[tid] = d
    return out


def apply(data, vid, answer, levers_, day, bots=None, run_id=None, dry=False, now=None, by=None, checks=None):
    """The model's answer through the white list. Returns {"tasks", "kept", "closed", "postpone", "orders", "dropped",
    "summary"}; writes tasks.json (unless dry) and the orders (unless dry). by — CHAT_BY: the admin's chat (the same checks;
    its tasks are added beside the open ones and marked, 22.11.2026: окно разговора со старостой). checks — the check of
    the open tasks (review / check_tasks; None — made here): with the answer's «review» it decides each open task — kept,
    helped, or closed with a reason (24.11.2026)."""
    import village
    now = time.time() if now is None else now
    bots = living(data, vid) if bots is None else bots
    if day is None:
        raise ValueError("игровой день неизвестен")
    dropped, kept, seen, flagged = [], [], set(), []
    if not isinstance(answer, dict):
        dropped.append({"what": "ответ", "why": "не объект (%s)" % type(answer).__name__})
        answer = {}
    rec0 = eldertasks.load(data, vid)
    decisions = {} if by == CHAT_BY else _decisions(answer, rec0, bots, dropped)
    if checks is None and by != CHAT_BY:
        try:
            checks = check_tasks(data, vid, day, bots, now, rec=rec0)
        except Exception:      # noqa: BLE001 — no check known: the open tasks kept as they are
            checks = {}
    standing_refs = {t.get("ref") for t in rec0.get("tasks") or [] if t.get("status", "open") == "open"
                     and t.get("by") in STANDING and _admin_open(t, day)}
    tasks_in, post_in, orders_in = (_dicts(answer, k, dropped) for k in ("tasks", "postpone", "orders"))
    import storeduty
    room = _room(data, vid, bots, now) if by != CHAT_BY else None   # (the bags or the stores short: room first — storeduty)
    for t in tasks_in:
        lid = str(t.get("lever") or "").strip().upper()
        if lid.startswith("G"):
            lv, why_not = goal_lever(t.get("goal") or t.get("what"), t.get("n", 1))
            if lv is None:
                dropped.append({"what": lid or "G", "why": why_not})
                continue
        else:
            lv = levers_.get(lid)
            if lv is None:
                dropped.append({"what": lid or "?", "why": "нет такого рычага"})
                continue
        if lv["ref"] in seen:
            dropped.append({"what": lid, "why": "повтор того же дела"})
            continue
        if by != CHAT_BY and lv["ref"] in standing_refs:
            dropped.append({"what": lid, "why": "такое дело уже стоит (от админа или постоянная забота)"})
            continue
        if len(kept) >= TASKS_MOST:
            dropped.append({"what": lid, "why": "больше %d дел" % TASKS_MOST})
            continue
        why = _sentence(t.get("why") or lv.get("why"))
        bad = _text_ok(lv["title"], "название") or _text_ok(why, "зачем")
        if bad:
            dropped.append({"what": lid, "why": bad})
            continue
        if not why:
            dropped.append({"what": lid, "why": "нет причины"})
            continue
        stocked = stocked_why(_census_things(data, bots), why) or storeduty.task_refusal(room, lv)
        if stocked:
            dropped.append({"what": lid, "why": stocked})
            continue
        ids, unknown = _who(t.get("who"), bots)
        if lv.get("whoFixed") is not None:  # (a ready pit's lever: the one who lit it, whatever names the answer gave)
            ids, unknown = list(lv["whoFixed"]), []
        if unknown and not ids:             # (named only people who do not live here: no «anyone» made of it)
            dropped.append({"what": lid, "why": "нет таких жителей: %s" % ", ".join(unknown)})
            continue
        if unknown:
            dropped.append({"what": lid, "why": "нет таких жителей: %s" % ", ".join(unknown)})
        seen.add(lv["ref"])
        if lv.get("blocked"):       # (allowed — the prompt guides — but shown to the admin)
            flagged.append({"what": lid, "why": "назначено заблокированное: %s" % lv["blocked"]["why"]})
        elif lv.get("offer") == "closed":
            flagged.append({"what": lid, "why": "назначено то, чего слой работы сейчас никому не предлагает"})
        kept.append(dict(lv, lever=lid, why=why, who=ids, prio=_prio(t.get("prio")), days=_days(t.get("days"), DAYS_DEFAULT)))
    # («drop» of a task whose lever the same answer assigns again: the task stays — said, not silently overruled)
    refs = {k["ref"] for k in kept}
    for t in _daily_open(rec0):
        d = decisions.get(str(t.get("id")))
        if d and d["do"] == "drop" and t.get("ref") in refs:
            decisions.pop(str(t["id"]))
            dropped.append({"what": "снять %s" % t["id"], "why": "тот же рычаг назначен в делах — дело оставлено"})
    post = []
    for p in post_in:
        lid = str(p.get("lever") or "").strip().upper()
        lv = levers_.get(lid)
        if lv is None or not lv.get("need"):
            dropped.append({"what": "отложить %s" % (lid or "?"), "why": "нет такого рычага"})
            continue
        if len(post) >= POSTPONE_MOST:
            dropped.append({"what": "отложить %s" % lid, "why": "больше %d отложенных" % POSTPONE_MOST})
            continue
        why = _sentence(p.get("why"))
        bad = _text_ok(why, "почему")
        if bad or not why:
            dropped.append({"what": "отложить %s" % lid, "why": bad or "нет причины"})
            continue
        if any(x["need"] == lv["need"] for x in post):
            continue
        post.append({"need": lv["need"], "why": why, "until": day + _days(p.get("days"), 1)})
    st = state(data, vid)
    od = st.get("orders") if isinstance(st.get("orders"), dict) and st["orders"].get("day") == day else {"day": day}
    orders, n_orders, n_prio = [], 0, 0
    for o in orders_in:
        kind = str(o.get("kind") or "")
        why = _sentence(o.get("why"))
        if kind == "priority":
            p_lid = str(o.get("project") or "").strip().upper()
            lv = levers_.get(p_lid)
            if not lv or lv.get("kind") != "project":
                dropped.append({"what": "срочность %s" % (p_lid or "?"), "why": "нет такого открытого заказа"})
                continue
            if n_prio >= PRIORITY_MOST:
                dropped.append({"what": "срочность %s" % p_lid, "why": "больше %d за раз" % PRIORITY_MOST})
                continue
            n_prio += 1
            prio = _prio(o.get("prio"), 1, 5, 3)
            res = None if dry else village.project_set(data, lv["project"], None, prio=prio)
            if res:
                dropped.append({"what": "срочность %s" % p_lid, "why": str(res)})
                n_prio -= 1
                continue
            orders.append({"kind": "priority", "project": lv["project"], "prio": prio, "why": why})
            continue
        if kind not in ("build", "architect"):
            dropped.append({"what": "заказ %s" % _cut(kind, 20), "why": "такого заказа нет"})
            continue
        if n_orders >= ORDERS_MOST:
            dropped.append({"what": "заказ %s" % kind, "why": "больше %d заказов" % ORDERS_MOST})
            continue
        # (the admin's chat keeps only its «at most ORDERS_MOST a message»: the day's caps are the daily run's own)
        if by != CHAT_BY and _int(od.get(kind), 0, 0, 99) >= 1:
            dropped.append({"what": "заказ %s" % kind, "why": "сегодня такой заказ уже был"})
            continue
        if kind == "build":
            ptype = str(o.get("type") or "")
            title = _cut(o.get("title"), TITLE_MAX)
            if ptype not in village.PROJECT_BRIEF:
                dropped.append({"what": "постройка", "why": "вид постройки не из списка: %s" % _cut(ptype, 20)})
                continue
            bad = _text_ok(title, "название") or _text_ok(why, "зачем")
            if bad or not title:
                dropped.append({"what": "постройка", "why": bad or "нет названия"})
                continue
            pid = None if dry else village.project_add(data, vid, "деревня", ptype, title, why=why, prio=3)
            orders.append({"kind": "build", "type": ptype, "title": title, "why": why, "project": pid})
        else:
            text = _cut(o.get("text"), 300)
            if not village.agent_on(data, vid, "architect"):
                dropped.append({"what": "архитектор", "why": "архитектор деревни выключен"})
                continue
            bad = _text_ok(text, "заявка") or (_text_ok(why, "зачем") if why else None) or \
                storeduty.order_refusal(room, text)
            if bad or len(text) < 3:
                dropped.append({"what": "архитектор", "why": bad or "нет текста заявки"})
                continue
            try:
                import village_architect
                rid = None if dry else village_architect.request(data, vid, text, by=None, origin=by)
            except ValueError as e:
                dropped.append({"what": "архитектор", "why": _cut(e, 120)})
                continue
            orders.append({"kind": "architect", "text": text, "why": why, "request": rid})
        n_orders += 1
        if by != CHAT_BY:
            od[kind] = _int(od.get(kind), 0, 0, 99) + 1
    summary = _cut(answer.get("summary"), 600)
    # What the village cannot do by itself (admin only, never to residents): the answer's «blocked», at most BLOCKED_MOST.
    blocked = []
    for x in _dicts(answer, "blocked", dropped)[:BLOCKED_MOST]:
        blocked.append({"lever": _cut(x.get("lever"), 10), "cause": _cut(x.get("cause"), 300), "needs": _cut(x.get("needs"), 300)})
    written = _write_tasks(data, vid, kept, post, day, run_id, st, now, dry, by=by, checks=checks, decisions=decisions)
    dropped += written.get("refused") or []
    if not dry:
        st = state(data, vid)
        if by != CHAT_BY:
            st["orders"] = od
        st["nextId"] = written["nextId"]
        save_state(data, vid, st)
    return {"tasks": written["tasks"], "kept": written.get("kept") or [], "closed": written.get("closed") or [],
            "postpone": post, "orders": orders, "dropped": dropped, "summary": summary, "blocked": blocked, "flagged": flagged}


def _admin_open(t, day):
    """An open task the admin's chat set, or one of the elder's standing duties (bagduty), not past its days: no daily
    run replaces it."""
    return t.get("by") in STANDING and t.get("status", "open") == "open" and \
        _int(t.get("until"), day, -10 ** 9, 10 ** 9) >= day


def _write_tasks(data, vid, kept, post, day, run_id, st, now, dry, by=None, checks=None, decisions=None):
    """tasks.json anew. The daily run (24.11.2026: the old tasks checked before new ones): a task of the answer by the
    lever of an open one IS that one (its id, first day and start kept; the residents, the why and the days the answer's —
    till 24.11 other residents named made a new id and closed the old «заменено»); an open task the answer does not repeat
    stands as it was, unless: done or wrong by the check — closed; the answer's «review» drops it — closed with the elder's
    reason, or keeps it (others named to help, more days, a new why); past its days — a day more while someone is at it,
    else closed «срок вышел» with what the check found. More than TASKS_MOST open: a new task more urgent takes the place
    of an old one nobody is doing (closed with that reason), else the new one is refused (returned in «refused»). The admin's
    chat's tasks and the standing duties stand beside, not counted. New ids go on from state.nextId, never reused.
    by — CHAT_BY: the new tasks are added and marked (a repeat — the same lever and residents — keeps its id), nothing open
    is closed, the postponed ones merged."""
    rec = eldertasks.load(data, vid)
    old = rec.get("tasks") or []
    chat = by == CHAT_BY
    checks, decisions = checks or {}, decisions or {}
    nid = int(st.get("nextId") or 1)
    used = {str(t.get("id")) for t in old}
    out, keep_ids, refused, closed_now = [], set(), [], []

    def is_open(t):
        return t.get("status", "open") == "open"

    def ends(t):
        return _int(t.get("until"), day, -10 ** 9, 10 ** 9)
    for k in kept:
        if chat:
            same = next((t for t in old if is_open(t) and t.get("ref") == k["ref"]
                         and sorted(map(str, t.get("who") or [])) == sorted(k["who"]) and str(t["id"]) not in keep_ids), None)
        else:
            same = next((t for t in old if is_open(t) and t.get("by") not in STANDING and t.get("ref") == k["ref"]
                         and str(t["id"]) not in keep_ids
                         and (checks.get(str(t["id"])) or {}).get("state") not in ("done", "wrong")), None)
        if same:
            tid = str(same["id"])
            frm = same.get("from", day)
        else:
            while "e%d" % nid in used:
                nid += 1
            tid = "e%d" % nid
            used.add(tid)
            nid += 1
            frm = day
        keep_ids.add(tid)
        row = {"id": tid, "kind": k["kind"], "need": k.get("need"), "key": k.get("key"), "arg": k.get("arg") or "",
               "title": k["title"], "why": k["why"], "who": k["who"], "prio": k["prio"], "from": frm,
               "until": max(day + k["days"], ends(same)) if same and not chat else day + k["days"],
               "status": "open", "note": "", "lever": k["lever"], "ref": k["ref"], "run": run_id,
               "made": (same or {}).get("made", round(now))}
        if same and not chat:
            row["firstRun"] = same.get("firstRun") or same.get("run")
            for f in ("check", "checks"):
                if same.get(f):
                    row[f] = same[f]
            if sorted(map(str, same.get("who") or [])) != sorted(k["who"]):
                row["note"] = "в помощь: %s" % (", ".join(k["who"]) or "кто свободен")
        if k.get("sign"):
            row["sign"] = k["sign"]
        if k.get("project") is not None:
            row["project"] = k["project"]
        if chat or (same or {}).get("by") == CHAT_BY:
            row["by"] = CHAT_BY
        row["_new"] = not same
        out.append(row)
    closed, standing, held = [], [], []
    for t in old:
        if str(t.get("id")) in keep_ids:
            continue
        if not is_open(t):
            closed.append(t)
            continue
        if chat or _admin_open(t, day):
            standing.append(t)
            continue
        t = dict(t)
        c, d = checks.get(str(t.get("id"))) or {}, decisions.get(str(t.get("id")))
        if t.get("by") in STANDING:             # (the chat's or a duty's, past its days)
            closed_now.append(_close(t, "dropped", "срок вышел", day, run_id, "проверка"))
        elif c.get("state") == "done":
            closed_now.append(_close(t, "done", "сделано: " + c["why"], day, run_id, "проверка"))
        elif c.get("state") == "wrong":
            closed_now.append(_close(t, "dropped", c["why"], day, run_id, "проверка"))
        elif d and d["do"] == "drop":
            closed_now.append(_close(t, "dropped", d["why"], day, run_id, "староста"))
        elif d:                                 # kept by the elder's word: others to help, more days, a new why
            if d.get("who") is not None and sorted(d["who"]) != sorted(map(str, t.get("who") or [])):
                t["who"], t["note"] = d["who"], "в помощь: %s" % (", ".join(d["who"]) or "кто свободен")
            if d.get("days"):
                t["until"] = max(ends(t), day + d["days"])
            elif ends(t) < day:
                t["until"] = day + 1
            if d.get("why"):
                t["why"] = d["why"]
            t["_firm"] = True
            held.append(t)
        elif ends(t) < day:
            if c.get("state") == "doing":
                t["until"], t["note"], t["_firm"] = day + 1, "продлено: делается", True
                held.append(t)
            else:
                closed_now.append(_close(t, "dropped", "срок вышел — %s: %s" % (
                    CHECK_WORDS.get(c.get("state"), "не проверено"), c.get("why") or "что с ним, не видно"), day, run_id,
                    "проверка"))
        else:
            t["_firm"] = c.get("state") == "doing"
            held.append(t)
    if not chat:
        # The cap: the answer's tasks and the firm old ones first; a new task MORE urgent than an old one nobody is doing
        # takes its place (the oldest of the least urgent first); what does not fit is refused, with the reason — an old
        # task as urgent is closed only by the elder's own «review» with its reason.
        new = [r for r in out if r["_new"]]
        n_open = len(out) + len(held)
        soft = sorted((t for t in held if not t.get("_firm")),
                      key=lambda t: (-_int(t.get("prio"), 2, 1, 3), _int(t.get("from"), day, -10 ** 9, 10 ** 9)))
        for r in sorted(new, key=lambda r: r["prio"]):
            if n_open <= TASKS_MOST:
                break
            victim = next((t for t in soft if _int(t.get("prio"), 2, 1, 3) > r["prio"]), None)
            if victim is None:
                continue
            soft.remove(victim)
            held.remove(victim)
            c = checks.get(str(victim["id"])) or {}
            closed_now.append(_close(victim, "dropped", "уступило место «%s» — %s: %s" % (
                r["title"], CHECK_WORDS.get(c.get("state"), "не проверено"), c.get("why") or ""), day, run_id, "место"))
            n_open -= 1
        for r in sorted(new, key=lambda r: r["prio"], reverse=True):
            if n_open <= TASKS_MOST:
                break
            out.remove(r)
            n_open -= 1
            refused.append({"what": r["lever"], "why": "уже %d дел: сначала доделать или снять старое (review)" % TASKS_MOST})
    for t in out + held:
        t.pop("_new", None)
        t.pop("_firm", None)
    # (the closed newest first: till 24.11 «closed[-CLOSED_KEEP:]» kept the oldest of a list that is newest first)
    tasks = out + held + standing + (closed_now + closed)[:CLOSED_KEEP]
    # Postponed needs: the chat's marked and merged with what stands; the daily run keeps the chat's not expired (one a need,
    # the admin's first).
    if chat:
        post = [dict(p, by=CHAT_BY) for p in post]
        post = post + [p for p in rec.get("postpone") or [] if p.get("need") not in {x["need"] for x in post}]
    else:
        kept_post = [p for p in rec.get("postpone") or [] if p.get("by") == CHAT_BY
                     and _int(p.get("until"), day, -10 ** 9, 10 ** 9) >= day]
        post = kept_post + [p for p in post if p["need"] not in {x.get("need") for x in kept_post}]
    if not dry:
        eldertasks.save(data, vid, {"day": day if not chat else rec.get("day", day), "run": run_id if not chat else rec.get("run"),
                                    "tasks": tasks, "postpone": post})
    return {"tasks": out, "kept": [str(t["id"]) for t in held], "nextId": nid, "refused": refused,
            "closed": [{"id": t["id"], "title": t.get("title"), "status": t["status"], "why": t.get("note"),
                        "by": (t.get("closed") or {}).get("by")} for t in closed_now]}


# ---- the call ----

def find_cli():
    import brains
    return brains.find_claude()


def ask(data, vid, prompt, model=None, system=None, images=None, cwd=None, cli=None, budget=RUN_BUDGET, timeout=RUN_TIMEOUT):
    """The model once, no tools, one turn (as village_architect.ask; images — up to two PNG files, as there). model —
    the village's own by default; system — the system prompt file (ELDER.md). (out dict, seconds)."""
    model = model or config(data, vid)["model"]
    cli = cli or os.environ.get("ELDER_CLI") or find_cli()
    if not cli:
        raise RuntimeError("не найден claude.exe (CLAUDE_CLI, PATH или приложение Claude)")
    argv = [sys.executable, cli] if str(cli).lower().endswith(".py") else [str(cli)]
    cmd = argv + ["-p", "--model", model, "--output-format", "json", "--tools", "", "--permission-mode", "dontAsk",
                  "--system-prompt-file", system or SYSTEM_FILE, "--max-turns", "1", "--no-session-persistence",
                  "--strict-mcp-config", "--disable-slash-commands", "--max-budget-usd", "%g" % budget]
    payload = prompt
    if images:
        if len(images) > 2:
            raise ValueError("не больше двух изображений за раз")
        import base64
        content = [{"type": "text", "text": prompt}]
        for path in images:
            with open(path, "rb") as f:
                raw = f.read(5 * 1024 * 1024 + 1)
            if len(raw) > 5 * 1024 * 1024 or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("ожидается PNG до 5 МБ")
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                       "data": base64.b64encode(raw).decode("ascii")}})
        cmd[cmd.index("--output-format") + 1] = "stream-json"
        cmd += ["--input-format", "stream-json", "--verbose"]
        payload = json.dumps({"type": "user", "message": {"role": "user", "content": content}}, ensure_ascii=False) + "\n"
    import brains
    import claude_accounts
    cwd = cwd or vdir(data, vid)
    os.makedirs(cwd, exist_ok=True)
    t0 = time.time()
    r = claude_accounts.run_cli(cmd, input=payload, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                cwd=cwd, env=claude_accounts.env(data, brains.clean_env()), timeout=timeout,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if "limit" in (r.stdout or "") and "resets" in (r.stdout or "") and not _switched.get("on"):
        reset = brains.limit_reset(r.stdout)
        acct = claude_accounts.active(data)["name"]
        if reset and claude_accounts.limited(data, acct, reset, argv[0]) != acct:
            _switched["on"] = True
            try:
                return ask(data, vid, prompt, model=model, system=system, images=images, cwd=cwd, cli=cli, budget=budget,
                           timeout=timeout)
            finally:
                _switched["on"] = False
    try:
        out = claude_accounts.cli_json(r.stdout)
        if not isinstance(out, dict):
            raise ValueError
    except ValueError:
        out = {"is_error": True, "result": (r.stdout or r.stderr or "no answer").strip()[-800:]}
    return out, time.time() - t0


def parse(text):
    """The JSON object of the answer (```json fences and words round it skipped)."""
    t = str(text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    if m:
        t = m.group(1)
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        raise ValueError("в ответе нет JSON")
    return json.loads(t[i:j + 1])


def _tokens(out):
    u = out.get("usage") or {}
    return {k: int(u.get(k) or 0) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                            "cache_creation_input_tokens")}


def _runlock(data):
    """claudebots/elder/run.lock: one run at a time across processes; a lock older than a run's timeout is stale."""
    os.makedirs(root(data), exist_ok=True)
    path = os.path.join(root(data), "run.lock")
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w") as f:
                f.write("%d %.0f" % (os.getpid(), time.time()))
            return path
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(path) > RUN_TIMEOUT + 120:
                    os.remove(path)
                    continue
            except OSError:
                continue
            return None
    return None


def _run_n(data, vid, day):
    folder = os.path.join(vdir(data, vid), "runs")
    try:
        names = os.listdir(folder)
    except OSError:
        return 1
    return 1 + sum(1 for n in names if n.startswith("%s-" % day) and n.endswith("-digest.txt"))


def run(data, vid, dry=False, cli=None, why="admin", now=None, force=False):
    """One run now: the digest, the call, the white list, the files. Returns {"kind", ...}. force — a dry run past the
    day's budget (the admin's own look)."""
    now = time.time() if now is None else now
    lock = _runlock(data)
    if not lock:
        return {"kind": "busy"}
    try:
        return _run(data, vid, dry, cli, why, now, force)
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


def _mark_tried(data, vid, why, day, now, **kv):
    """The schedule moved on as soon as a run was tried, whatever came of it (22.11.2026: a failed run must not be paid
    again every minute): the day's run — not before the next game day; a step's — not again this day; an ask — cleared."""
    st = state(data, vid)
    if day is not None:
        if why in ("day", "ask", "admin"):
            st["lastDay"] = day
        elif why == "step":
            st["extraDay"] = day
    st.update(lastTry=round(now), ask=False, **kv)
    save_state(data, vid, st)
    return st


def _run(data, vid, dry, cli, why, now, force=False):
    cfg = config(data, vid)
    st = state(data, vid)
    text, lv, info = build(data, vid, now, write=not dry)
    day = info["day"]
    if day is None:
        return {"kind": "noday", "error": "игровой день неизвестен (нет свежего календаря сервера)"}
    n = _run_n(data, vid, day)
    run_id = "%s-%d" % (day, n)
    runs = os.path.join(vdir(data, vid), "runs")
    p_digest = os.path.join(runs, "%s-digest.txt" % run_id)
    p_answer = os.path.join(runs, "%s-answer.json" % run_id)
    p_applied = os.path.join(runs, "%s-applied.json" % run_id)
    _write_text(p_digest, text)
    base = {"vid": vid, "day": day, "model": cfg["model"], "why": why}
    spent = spent_day(data, vid, now)
    if spent >= cfg["budgetDayUsd"] and not (dry and force):
        if not dry:
            _log(data, dict(base, kind="budget", cost=0, seconds=0, tasks=0, dropped=0))
            st.update(lastError="бюджет на сутки исчерпан (%.2f из %.2f $)" % (spent, cfg["budgetDayUsd"]), budgetDay=day, ask=False)
            save_state(data, vid, st)
        return {"kind": "budget", "spent": spent}
    try:
        out, secs = ask(data, vid, text, model=cfg["model"], cli=cli)
    except Exception as ex:      # noqa: BLE001
        out, secs = {"is_error": True, "result": "%s: %s" % (type(ex).__name__, ex)}, 0.0
    out = out if isinstance(out, dict) else {"is_error": True, "result": "ответ не объект"}
    cost = _fnum(out.get("total_cost_usd") or 0) or 0.0
    raw = str(out.get("result") or "")
    rec = dict(base, seconds=round(secs, 1), cost=round(cost, 4), tokens=_tokens(out), run=run_id)
    if dry:
        # (a dry run pays for its call too: logged, so the day's budget sees it; state and tasks untouched)
        _log(data, dict(rec, kind="dry", tasks=0, dropped=0))
    else:
        # The schedule moves on at once, before the answer is read: whatever breaks below, the call is not made again.
        _mark_tried(data, vid, why, day, now)
    if out.get("is_error"):
        kind = "limit" if ("limit" in raw and "reset" in raw) else "error"
        _write(p_answer, {"error": _cut(raw, 2000)})
        if not dry:
            _log(data, dict(rec, kind=kind, tasks=0, dropped=0))
            _mark_tried(data, vid, why, day, now, lastError=_cut(raw, 300), lastErrorKind=kind, lastErrorT=round(now))
        return {"kind": kind, "error": _cut(raw, 300)}
    kind, applied, err = "error", None, None
    try:
        try:
            answer = parse(raw)
        except ValueError as e:
            _write(p_answer, {"raw": _cut(raw, 8000), "error": str(e)})
            err = "ответ не читается: %s" % e
            return {"kind": "error", "error": err}
        _write(p_answer, answer)
        try:
            applied = apply(data, vid, answer, lv, day, bots=info["bots"], run_id=run_id, dry=dry, now=now,
                            checks=info.get("checks"))
        except Exception as ex:      # noqa: BLE001 — the answer could not be applied: logged, tasks.json as it was
            err = "ответ не применён: %s: %s" % (type(ex).__name__, _cut(ex, 200))
            _write(p_applied, {"error": err, "run": run_id, "skipped": info["skipped"], "cut": info["cut"]})
            return {"kind": "error", "error": err}
        applied.update(skipped=info["skipped"], cut=info["cut"], dry=bool(dry), run=run_id)
        _write(p_applied, applied)
        if dry:
            return dict(applied, kind="dry")
        st = state(data, vid)
        st.update(lastStep=info["step"], lastRun=round(now), lastRunId=run_id, lastError=None, lastErrorKind=None,
                  sig=info["sig"], summary=applied["summary"], blocked=applied["blocked"], members=list(info["bots"]), ask=False,
                  lastDigestPath=p_digest, lastAnswerPath=p_answer, lastAppliedPath=p_applied)
        save_state(data, vid, st)
        kind = "ok"
        return dict(applied, kind="ok")
    finally:
        if not dry:
            drop_digest(data, vid)      # (the day's tasks and orders changed: the admin's chat reads them anew)
            _log(data, dict(rec, kind=kind, tasks=len((applied or {}).get("tasks") or []),
                            dropped=len((applied or {}).get("dropped") or []), **({"error": err} if err else {})))
            if err:
                _mark_tried(data, vid, why, day, now, lastError=err, lastErrorKind="error", lastErrorT=round(now))


# ---- when ----

def due(data, vid, now=None, board=None):
    """Why this village's elder should run now («ask», «day», «step»), or None."""
    import ladder
    import village
    now = time.time() if now is None else now
    if not village.agent_on(data, vid, "elder"):
        return None
    if not living(data, vid, board):
        return None
    st = state(data, vid)
    day, hour, fresh = clock(data, now)
    if day is None:
        return None                     # (the game's day unknown: nothing runs, an ask waits)
    last = _fnum(st.get("lastDay")) if st.get("lastDay") is not None else None
    if last is not None and last > day + 2:
        # A world reset or a bad write: the elder would sleep for ever — taken as yesterday, and said so.
        _log(data, {"vid": vid, "day": day, "kind": "reset", "cost": 0, "note": "lastDay %s > игровой день %s: считаю %s"
                    % (st.get("lastDay"), day, day - 1)})
        st["lastDay"] = last = day - 1
        save_state(data, vid, st)
    if st.get("ask"):
        return "ask"
    if not fresh:
        return None
    if (last is None or day > last) and (hour is None or hour >= HOUR_FROM):
        return "day"
    step = (ladder.read(data, vid) or {}).get("step")
    if st.get("lastRun") and step != st.get("lastStep") and st.get("extraDay") != day:
        return "step"
    return None


def tick(data, now=None, cli=None):
    """The service's step: at most one village's run. Returns what was done, or None."""
    import village
    now = time.time() if now is None else now
    try:
        b = village.load(data)
    except Exception:      # noqa: BLE001
        return None
    vids = []
    for v in b.get("villages") or []:
        if village._agent_flag(v, "elder"):
            vids.append(v["id"])
        elif state(data, v["id"]).get("ask"):       # (an ask left while off does not fire at the switch-on)
            st = state(data, v["id"])
            st["ask"] = False
            save_state(data, v["id"], st)

    def last_seen(vid):
        st = state(data, vid)
        return max(_fnum(st.get("lastRun") or 0) or 0, _fnum(st.get("lastTry") or 0) or 0)
    vids.sort(key=last_seen)
    _duties(data, vids, now)
    errors = []
    for vid in vids:
        try:
            res = _tick_one(data, vid, now, b, cli)
        except Exception as ex:      # noqa: BLE001 — one village's failure never stops the others' turn
            errors.append("%s: %s: %s" % (vid, type(ex).__name__, _cut(ex, 200)))
            try:
                day = clock(data, now)[0]
                _log(data, {"vid": vid, "day": day, "kind": "error", "cost": 0, "error": errors[-1]})
                _mark_tried(data, vid, state(data, vid).get("_why") or "day", day, now, lastError=errors[-1],
                            lastErrorKind="error", lastErrorT=round(now))
            except Exception:      # noqa: BLE001
                pass
            continue
        if res is not None:
            return res
    if errors:
        raise RuntimeError("староста: " + "; ".join(errors))
    return None


def _duties(data, vids, now):
    """The elder's standing duties, without the model (storeduty: room in the bags and the stores, first; bagduty: bags on
    the back for residents whose bags are full; armsduty: a spear each)."""
    try:
        import storeduty                # room: unload, a new store — before the bags, which read its numbers
        for vid, words in storeduty.tick_all(data, vids, now):
            _log(data, {"vid": vid, "day": clock(data, now)[0], "kind": "duty", "duty": storeduty.DUTY_BY, "cost": 0,
                        "words": _cut(words, 300)})
    except Exception:      # noqa: BLE001 — a duty's failure never stops the elder's run
        pass
    try:
        import bagduty
        for vid, words in bagduty.tick_all(data, vids, now):
            _log(data, {"vid": vid, "day": clock(data, now)[0], "kind": "duty", "duty": bagduty.DUTY_BY, "cost": 0,
                        "words": _cut(words, 300)})
    except Exception:      # noqa: BLE001 — a duty's failure never stops the elder's run
        pass
    try:
        import armsduty                 # a weapon carried: a spear for each resident without one (armsduty.py)
        for vid, words in armsduty.tick_all(data, vids, now):
            _log(data, {"vid": vid, "day": clock(data, now)[0], "kind": "duty", "duty": armsduty.DUTY_BY, "cost": 0,
                        "words": _cut(words, 300)})
    except Exception:      # noqa: BLE001
        pass


def _tick_one(data, vid, now, b, cli):
    why = due(data, vid, now, b)
    if not why:
        return None
    cfg = config(data, vid)
    st = state(data, vid)
    day = clock(data, now)[0]
    st["_why"] = why                    # (what a crash below backs off from)
    save_state(data, vid, st)
    if spent_day(data, vid, now) >= cfg["budgetDayUsd"]:
        if st.get("budgetDay") != day or st.get("ask"):
            _log(data, {"vid": vid, "day": day, "model": cfg["model"], "kind": "budget", "cost": 0, "seconds": 0,
                        "tasks": 0, "dropped": 0, "why": why})
            st.update(budgetDay=day, lastError="бюджет на сутки исчерпан", ask=False)
            save_state(data, vid, st)
        return None
    if why == "step":
        import ladder
        lad = ladder.read(data, vid)
        stalls = ((_read(os.path.join(data, "claudebots", "stalls.json"), {}) or {}).get("villages") or {}).get(str(vid)) or []
        if signature(lad, eldertasks.load(data, vid), stalls) == st.get("sig"):
            st.update(lastStep=lad.get("step"), extraDay=day)
            save_state(data, vid, st)
            _log(data, {"vid": vid, "day": day, "model": cfg["model"], "kind": "quiet", "cost": 0, "seconds": 0,
                        "tasks": 0, "dropped": 0, "why": why})
            return None
    res = run(data, vid, cli=cli, why=why, now=now)
    if res.get("kind") == "noday":
        return None
    return dict(res, vid=vid, why=why)


# ---- the admin's chat with the elder (22.11.2026: окно разговора со старостой) ----
# The admin writes in the panel (text, up to two PNG pictures); the service answers one message at a time with one model
# call: the village's digest, the vision, the last messages, the new one with its pictures. What the elder may do by the
# talk is a white list (CHAT_SYSTEM_FILE): words, the village's vision, an architect's request with a reference picture,
# tasks / postponing / orders through the same apply() as the daily run. Residents and players never see the talk.

VID_RX = re.compile(r"^[\w-]{1,40}$")


def _safe_vid(vid):
    """The village id as the board keeps it; ValueError for anything that could leave the elder's folder."""
    if vid is None or not VID_RX.match(str(vid)):
        raise ValueError("нет такой деревни")
    return _vid(vid)


def _chat_path(data, vid):
    return os.path.join(vdir(data, vid), "chat.jsonl")


def _img_dir(data, vid):
    return os.path.join(vdir(data, vid), "chat")


def _mark_path(data, vid):
    """A file present while the village has an admin's message not answered (the service's 5-second look is cheap)."""
    return os.path.join(vdir(data, vid), "chat.pending")


class _ChatLock:
    """claudebots/elder/<vid>/chat.lock: the panel appends and the service rewrites chat.jsonl from two processes."""

    def __init__(self, data, vid, wait=5.0):
        self.path = os.path.join(vdir(data, vid), "chat.lock")
        self.wait = wait

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        end = time.time() + self.wait
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.path) > 30:
                        os.remove(self.path)
                        continue
                except OSError:
                    continue
                if time.time() > end:
                    raise RuntimeError("разговор со старостой занят — попробуй ещё раз")
                time.sleep(0.05)

    def __exit__(self, *exc):
        try:
            os.remove(self.path)
        except OSError:
            pass
        return False


def _chat_rows(data, vid):
    return _jsonl(_chat_path(data, vid))


def _chat_rewrite(data, vid, rows):
    path = _chat_path(data, vid)
    jsonio.write_text(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def _next_id(rows):
    return 1 + max([_int(r.get("id"), 0, 0, 10 ** 12) for r in rows] or [0])


def _mark(data, vid, rows):
    """The pending mark kept as the rows say."""
    p = _mark_path(data, vid)
    if any(r.get("from") == "admin" and r.get("pending") for r in rows):
        if not os.path.exists(p):
            _write_text(p, str(round(time.time())))
    else:
        try:
            os.remove(p)
        except OSError:
            pass


def _png(raw):
    """None when raw is a PNG that fits, else the admin's words why not."""
    if not isinstance(raw, (bytes, bytearray)) or not bytes(raw[:8]) == PNG_MAGIC:
        return "картинка не PNG (панель переводит картинку в PNG сама — попробуй вставить её ещё раз)"
    if len(raw) > IMAGE_MAX:
        return "картинка больше 5 МБ"
    return None


def _store_image(data, vid, raw):
    iid = os.urandom(8).hex()
    os.makedirs(_img_dir(data, vid), exist_ok=True)
    with open(os.path.join(_img_dir(data, vid), iid + ".png"), "wb") as f:
        f.write(bytes(raw))
    return iid


def chat_image(data, vid, image_id):
    """The absolute path of a picture of the village's talk, or None (an id is hex only: no path tricks)."""
    try:
        vid = _safe_vid(vid)
    except ValueError:
        return None
    if not isinstance(image_id, str) or not IMAGE_ID_RX.match(image_id):
        return None
    folder = os.path.abspath(_img_dir(data, vid))
    path = os.path.abspath(os.path.join(folder, image_id + ".png"))
    if os.path.dirname(path) != folder or not os.path.isfile(path):
        return None
    return path


def _village_exists(data, vid):
    import village
    if village.village_of(village.load(data), vid) is None:
        raise ValueError("нет такой деревни")


def chat_say(data, vid, text, images=None):
    """The admin's message to the village's elder, queued for the service to answer. images — PNG bytes (at most two).
    Returns {"id": n}; ValueError with plain words for the admin."""
    import village
    vid = _safe_vid(vid)
    _village_exists(data, vid)
    if not village.agent_on(data, vid, "elder"):
        raise ValueError("староста этой деревни выключен — включи его в блоке „Системные агенты деревни“")
    text = str(text or "").strip()
    if len(text) > CHAT_TEXT_MAX:
        raise ValueError("сообщение длиннее %d знаков — сократи его" % CHAT_TEXT_MAX)
    images = list(images or [])
    if not text and not images:
        raise ValueError("пустое сообщение: напиши текст или приложи картинку")
    if len(images) > CHAT_IMAGES_MOST:
        raise ValueError("не больше двух картинок в одном сообщении")
    for raw in images:
        bad = _png(raw)
        if bad:
            raise ValueError(bad)
    with _ChatLock(data, vid):
        rows = _chat_rows(data, vid)
        if any(r.get("from") == "admin" and r.get("pending") for r in rows):
            raise ValueError("староста ещё отвечает на прошлое сообщение")
        ids = [_store_image(data, vid, raw) for raw in images]
        n = _next_id(rows)
        row = {"id": n, "t": round(time.time(), 1), "from": "admin", "text": text, "images": ids, "actions": [], "pending": True}
        jsonio.append_line(_chat_path(data, vid), row)
        _mark(data, vid, rows + [row])
    return {"id": n}


def _row_out(r):
    return {"id": _int(r.get("id"), 0, 0, 10 ** 12), "t": r.get("t"), "from": "elder" if r.get("from") == "elder" else "admin",
            "text": str(r.get("text") or ""), "images": [{"id": i} for i in r.get("images") or [] if isinstance(i, str)],
            "actions": [a for a in r.get("actions") or [] if isinstance(a, dict)], "pending": bool(r.get("pending")),
            "error": r.get("error") or None, "cost": r.get("cost")}


def chat_list(data, vid, since=0):
    """{"messages": [rows with id > since], "busy", "vision", "on"} of the village's talk (for the panel)."""
    import village
    vid = _safe_vid(vid)
    since = _int(since, 0, 0, 10 ** 12)
    rows = _chat_rows(data, vid)
    vis = vision(data, vid)
    return {"messages": [_row_out(r) for r in rows if _int(r.get("id"), 0, 0, 10 ** 12) > since],
            "busy": any(r.get("from") == "admin" and r.get("pending") for r in rows),
            "vision": {"text": vis["text"], "images": vis["images"], "t": vis.get("t")} if vis else None,
            "on": bool(village.agent_on(data, vid, "elder"))}


def _vision_path(data, vid):
    return os.path.join(vdir(data, vid), "vision.json")


def vision(data, vid):
    """The village's vision — the admin's standing wish for the whole village: {text, images: [ids], t, by}, or None."""
    try:
        vid = _safe_vid(vid)
    except ValueError:
        return None
    v = _read(_vision_path(data, vid))
    if not isinstance(v, dict) or not str(v.get("text") or "").strip():
        return None
    imgs = [i for i in v.get("images") or [] if isinstance(i, str) and chat_image(data, vid, i)]
    return {"text": str(v["text"]), "images": imgs, "t": v.get("t"), "by": v.get("by") or "admin"}


def set_vision(data, vid, text, images=None, by="admin"):
    """The village's vision set: text ≤ VISION_MAX; images — ids of the talk's pictures or PNG bytes (at most two)."""
    vid = _safe_vid(vid)
    text = str(text or "").strip()
    if not text:
        raise ValueError("замысел без слов: напиши, какой должна стать деревня")
    if len(text) > VISION_MAX:
        raise ValueError("замысел — не длиннее %d знаков" % VISION_MAX)
    images = list(images or [])
    if len(images) > CHAT_IMAGES_MOST:
        raise ValueError("у замысла не больше двух картинок")
    ids = []
    for x in images:
        if isinstance(x, (bytes, bytearray)):
            bad = _png(x)
            if bad:
                raise ValueError(bad)
            ids.append(_store_image(data, vid, x))
        elif chat_image(data, vid, x):
            ids.append(x)
        else:
            raise ValueError("нет такой картинки в разговоре")
    rec = {"text": text, "images": ids, "t": round(time.time()), "by": str(by or "admin")}
    _write(_vision_path(data, vid), rec)
    return rec


def clear_vision(data, vid):
    """The vision removed; True when there was one."""
    vid = _safe_vid(vid)
    try:
        os.remove(_vision_path(data, vid))
        return True
    except OSError:
        return False


def drop_digest(data, vid):
    """The chat's cached digest of the village forgotten (after a chat action or a daily run changed what it tells)."""
    _digests.pop((os.path.abspath(data), str(vid)), None)


def _digest_cached(data, vid, now):
    """(text, levers, info) of the village, built at most once in DIGEST_CACHE seconds for the chat (no closures saved)."""
    key = (os.path.abspath(data), str(vid))
    hit = _digests.get(key)
    if hit and 0 <= now - hit[0] < DIGEST_CACHE:
        return hit[1], hit[2], hit[3]
    text, lv, info = build(data, vid, now, write=False)
    _digests[key] = (now, text, lv, info)
    return text, lv, info


def _chat_prompt(data, vid, digest_text, row, rows):
    vis = vision(data, vid)
    hist = [r for r in rows if _int(r.get("id"), 0, 0, 10 ** 12) < _int(row.get("id"), 0, 0, 10 ** 12)][-CHAT_HISTORY:]
    L = ["# Сводка деревни (её собрал код)", digest_text or "(сводка не собралась)", "",
         "# Замысел деревни сейчас", vis["text"] if vis else "(замысла нет)", "", "# Разговор до этого"]
    for r in hist:
        L.append("%s: %s%s" % ("Ты" if r.get("from") == "elder" else "Админ", _cut(r.get("text"), 600) or "(без слов)",
                               " [картинок: %d]" % len(r.get("images") or []) if r.get("images") else ""))
    if not hist:
        L.append("(это первое сообщение)")
    n = len(row.get("images") or [])
    L += ["", "# Новое сообщение админа", str(row.get("text") or "") or "(без слов)",
          "(к этому сообщению приложено картинок: %d — они перед тобой)" % n if n else "(картинок нет)", "",
          "Ответь одним JSON по формату из инструкции."]
    return "\n".join(L)


def _chat_finish(data, vid, msg_id, error=None, reply=None, actions=None, cost=None):
    """The admin's row answered: pending cleared; error on it, or the elder's row after it. The elder's row id or None."""
    with _ChatLock(data, vid, wait=15.0):
        rows = _chat_rows(data, vid)
        for r in rows:
            if r.get("from") == "admin" and _int(r.get("id"), 0, 0, 10 ** 12) == msg_id:
                r["pending"] = False
                if error:
                    r["error"] = error
        eid = None
        if not error:
            eid = _next_id(rows)
            rows.append({"id": eid, "t": round(time.time(), 1), "from": "elder", "text": reply or "", "images": [],
                         "actions": actions or [], "pending": False, "cost": cost})
        _chat_rewrite(data, vid, rows)
        _mark(data, vid, rows)
    return eid


def _act(text, kind="done"):
    return {"kind": kind, "text": text}


def _chat_architect(data, vid, a, row, bots):
    import village
    import village_architect as va
    if not village.agent_on(data, vid, "architect"):
        raise ValueError("архитектор деревни выключен — включи его в блоке „Системные агенты деревни“")
    text = " ".join(str(a.get("text") or "").split())[:ARCH_TEXT_MAX]
    if len(text) < 3:
        raise ValueError("нет описания постройки")
    bad = bad_words(text)
    if bad:
        raise ValueError("в описании для жителей служебное слово «%s»" % bad)
    why = " ".join(str(a.get("why") or "").split())
    who, extra = None, ""
    if str(a.get("for") or "").strip():
        ids, _ = _who([a.get("for")], bots)
        if ids:
            who = bots[ids[0]]
        else:
            extra = " (жителя «%s» здесь нет — заявка без адресата)" % _cut(a.get("for"), 30)
    note = _cut("зачем: %s%s" % (why or "—", "; для: %s" % who if who else ""), ARCH_NOTE_MAX)
    refs = [p for p in (chat_image(data, vid, i) for i in (row.get("images") or [])[:CHAT_IMAGES_MOST]) if p] \
        if a.get("with_images") else []
    before = {r.get("id"): bool(r.get("refImages")) for r in va.requests(data, vid)}
    # (by None, as the daily run: the board's «заказал …» is read by residents — the origin rides in its own field)
    rid = va.request(data, vid, text, by=None, by_name=None, for_=who, ref_images=refs or None, note=note, origin=CHAT_BY)
    has = bool((va.load_req(data, vid, rid) or {}).get("refImages"))
    if rid in before:
        return "такая заявка уже есть (№ %s)%s%s" % (rid, ", приложил к ней образец" if has and not before[rid] and refs else
                                                    "; образец к ней не приложен" if refs and not has else "", extra)
    return "отдал архитектору заявку № %s%s%s" % (rid, " с образцом" if has else "", extra)


def _chat_tasks(data, vid, a, row, lv, bots, day, now):
    if day is None:
        raise ValueError("игровой день неизвестен (сервер выключен) — дела назначить можно, когда он запущен")
    sub = {k: a.get(k) for k in ("tasks", "postpone", "orders") if a.get(k) is not None}
    res = apply(data, vid, sub, lv, day, bots=bots, run_id="chat-%s" % row.get("id"), now=now, by=CHAT_BY)
    out = []
    for t in res["tasks"]:
        out.append(_act("назначил дело: %s (%s)" % (t.get("title"), ", ".join(bots.get(str(w), str(w)) for w in t.get("who") or [])
                                                     or "кто свободен")))
    for p in res["postpone"]:
        out.append(_act("отложил: %s" % p.get("need")))
    for o in res["orders"]:
        if o["kind"] == "build":
            out.append(_act("заказал постройку «%s» (заказ № %s)" % (o.get("title"), o.get("project"))))
        elif o["kind"] == "architect":
            out.append(_act("отдал архитектору заявку № %s" % o.get("request")))
        else:
            out.append(_act("поменял срочность заказа № %s на %s" % (o.get("project"), o.get("prio"))))
    for d in res["dropped"]:
        out.append(_act("не выполнено: %s — %s" % (d.get("what"), d.get("why")), "skip"))
    return out


def _chat_actions(data, vid, actions, row, lv, bots, day, now):
    """The answer's actions through the chat's white list: [{kind: done|skip, text}] — what was really done."""
    done = []
    if actions is None:
        return done
    if not isinstance(actions, list):
        return [_act("не выполнено: действия не списком", "skip")]
    n_arch = 0
    for a in actions[:CHAT_ACTIONS_MOST]:
        if not isinstance(a, dict):
            done.append(_act("не выполнено: непонятное действие", "skip"))
            continue
        kind = str(a.get("kind") or "")
        try:
            if kind == "note":
                continue
            if kind == "vision":
                text = str(a.get("text") or "").strip()[:VISION_MAX]
                imgs = [i for i in (row.get("images") or [])[:CHAT_IMAGES_MOST] if chat_image(data, vid, i)] \
                    if a.get("keep_images") else []
                set_vision(data, vid, text, imgs, by="admin")
                done.append(_act("записал замысел деревни" + (" с образцами (%d)" % len(imgs) if imgs else "")))
            elif kind == "vision_clear":
                done.append(_act("убрал замысел деревни" if clear_vision(data, vid) else "замысла и не было"))
            elif kind == "architect":
                if n_arch >= CHAT_ARCHITECT_MOST:
                    raise ValueError("больше %d заявок архитектору за одно сообщение" % CHAT_ARCHITECT_MOST)
                done.append(_act(_chat_architect(data, vid, a, row, bots)))
                n_arch += 1                     # (a refused one does not count)
            elif kind == "tasks":
                done += _chat_tasks(data, vid, a, row, lv, bots, day, now)
            else:
                done.append(_act("не выполнено: «%s» — такого действия нет" % _cut(kind, 30), "skip"))
        except ValueError as e:
            done.append(_act("не выполнено: %s — %s" % (kind, _cut(e, 200)), "skip"))
    if len(actions) > CHAT_ACTIONS_MOST:
        done.append(_act("не выполнено: больше %d действий за раз" % CHAT_ACTIONS_MOST, "skip"))
    if any(x["kind"] == "done" for x in done):
        drop_digest(data, vid)          # (the vision, the tasks or the requests changed: the next message sees them)
    return done


def _chat_answer(data, vid, row, now, cli):
    import village
    cfg = config(data, vid)
    day = clock(data, now)[0]
    base = {"vid": vid, "day": day, "model": cfg["model"], "kind": "chat", "msg": row.get("id")}
    mid = _int(row.get("id"), 0, 0, 10 ** 12)
    if not village.agent_on(data, vid, "elder"):
        _chat_finish(data, vid, mid, error="староста этой деревни выключен — сообщение осталось без ответа")
        return {"kind": "off", "vid": vid}
    spent = spent_day(data, vid, now)
    if spent >= cfg["budgetDayUsd"]:
        _log(data, dict(base, result="budget", cost=0, seconds=0))
        _chat_finish(data, vid, mid, error="дневной потолок старосты исчерпан — подними его в блоке агентов")
        return {"kind": "budget", "vid": vid}
    try:
        text, lv, info = _digest_cached(data, vid, now)
    except Exception as ex:      # noqa: BLE001 — the talk goes on without the digest
        text, lv, info = "(сводка не собралась: %s)" % _cut(ex, 120), {}, {}
    bots = info.get("bots") if isinstance(info.get("bots"), dict) else living(data, vid)
    prompt = _chat_prompt(data, vid, text, row, _chat_rows(data, vid))
    imgs = [p for p in (chat_image(data, vid, i) for i in (row.get("images") or [])[:CHAT_IMAGES_MOST]) if p]
    try:
        out, secs = ask(data, vid, prompt, model=cfg["model"], system=CHAT_SYSTEM_FILE, images=imgs or None, cli=cli)
    except Exception as ex:      # noqa: BLE001
        out, secs = {"is_error": True, "result": "%s: %s" % (type(ex).__name__, ex)}, 0.0
    out = out if isinstance(out, dict) else {"is_error": True, "result": "ответ не объект"}
    cost = _fnum(out.get("total_cost_usd") or 0) or 0.0
    raw = str(out.get("result") or "")
    limit = bool(out.get("is_error")) and "limit" in raw and "reset" in raw
    # (the cost first, before the answer is read: a broken answer is paid all the same and counts in the day's budget)
    _log(data, dict(base, result="limit" if limit else "error" if out.get("is_error") else "ok", cost=round(cost, 4),
                    seconds=round(secs, 1), tokens=_tokens(out), images=len(imgs)))
    if out.get("is_error"):
        _chat_finish(data, vid, mid, error="у подписки кончился лимит вызовов — напиши старосте позже" if limit
                     else "вызов старосты не удался: %s" % _cut(raw, 200))
        return {"kind": "limit" if limit else "error", "vid": vid}
    try:
        answer = parse(raw)
        if not isinstance(answer, dict):
            raise ValueError("не объект")
    except ValueError:
        _chat_finish(data, vid, mid, error="ответ старосты не читается — напиши ещё раз")
        return {"kind": "error", "vid": vid}
    reply = str(answer.get("reply") or "").strip()
    reply = reply if len(reply) <= CHAT_REPLY_MAX else reply[:CHAT_REPLY_MAX - 1].rstrip() + "…"
    actions = _chat_actions(data, vid, answer.get("actions"), row, lv, bots, day, now)
    eid = _chat_finish(data, vid, mid, reply=reply or "(без слов)", actions=actions, cost=round(cost, 4))
    return {"kind": "ok", "vid": vid, "id": eid, "actions": actions}


CHAT_STALE = 900            # seconds: a message not answered this long is closed «не ответил»
MARK_LOOK = 60              # seconds between the looks at a village's chat file when its pending mark is missing
_looked = {}                # (data, folder name) -> (looked at, the chat file's mtime then)


def _mark_lost(data, name, now):
    """Whether a village without the pending mark has a pending message all the same (a mark lost to a crash or a
    hand-edit): at most once a MARK_LOOK, and only when its chat file changed since the last look; the mark made again."""
    key = (os.path.abspath(data), name)
    path = os.path.join(root(data), name, "chat.jsonl")
    last = _looked.get(key)
    if last and 0 <= now - last[0] < MARK_LOOK:
        return False
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        _looked[key] = (now, 0)
        return False
    _looked[key] = (now, mtime)
    if last and mtime <= last[1]:
        return False
    if not any(r.get("from") == "admin" and r.get("pending") for r in _jsonl(path, 50)):
        return False
    try:
        _write_text(os.path.join(root(data), name, "chat.pending"), str(round(now)))
    except OSError:
        pass
    return True


def chat_cancel(data, vid):
    """The admin's pending message closed with «отменено» (the admin may write again). True when there was one. A call
    already running still adds its answer after it."""
    vid = _safe_vid(vid)
    with _ChatLock(data, vid):
        rows = _chat_rows(data, vid)
        hit = False
        for r in rows:
            if r.get("from") == "admin" and r.get("pending"):
                r["pending"], r["error"], hit = False, "отменено", True
        if hit:
            _chat_rewrite(data, vid, rows)
        _mark(data, vid, rows)
    return hit


def chat_tick(data, now=None, cli=None):
    """The service's beat: one admin's message answered (the oldest of any village), or None. Runs while the game server
    is off too (the digest then says the calendar is unknown); shares the daily run's lock."""
    now = time.time() if now is None else now
    try:
        names = os.listdir(root(data))
    except OSError:
        return None
    waiting = [n for n in names if os.path.exists(os.path.join(root(data), n, "chat.pending")) or _mark_lost(data, n, now)]
    if not waiting:
        return None
    lock = _runlock(data)
    if not lock:
        return None
    try:
        found = []
        for n in waiting:
            try:
                vid = _safe_vid(n)
            except ValueError:
                continue
            rows = _chat_rows(data, vid)
            row = next((r for r in rows if r.get("from") == "admin" and r.get("pending")), None)
            if row is not None and now - (_fnum(row.get("t") or 0) or 0) > CHAT_STALE:
                # (no call runs while this lock is held: a message this old was never answered — the admin may write again)
                _chat_finish(data, vid, _int(row.get("id"), 0, 0, 10 ** 12), error="староста не ответил — отправь ещё раз")
                continue
            if row is None:
                with _ChatLock(data, vid):
                    _mark(data, vid, _chat_rows(data, vid))
                continue
            found.append((_fnum(row.get("t") or 0) or 0, vid, row))
        if not found:
            return None
        _, vid, row = min(found, key=lambda x: x[0])
        try:
            _village_exists(data, vid)
            return _chat_answer(data, vid, row, now, cli)
        except Exception as ex:      # noqa: BLE001 — a message that broke is answered with the reason, never retried for ever
            _chat_finish(data, vid, _int(row.get("id"), 0, 0, 10 ** 12),
                         error="не вышло ответить: %s" % _cut(ex, 200))
            return {"kind": "error", "vid": vid}
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


# ---- for the panel ----

def status(data, vid):
    st = state(data, vid)
    cfg = config(data, vid)
    import village
    return {"on": village.agent_on(data, vid, "elder"), "model": cfg["model"], "lastRun": st.get("lastRun"),
            "lastDay": st.get("lastDay"), "lastError": st.get("lastError"), "spentDay": round(spent_day(data, vid), 4),
            "budgetDayUsd": cfg["budgetDayUsd"], "summary": st.get("summary") or "",
            "blocked": [x for x in st.get("blocked") or [] if isinstance(x, dict)],
            "tasks": eldertasks.active(data, vid), "postponed": eldertasks.postponed(data, vid),
            "closed": [{"id": t.get("id"), "title": t.get("title"), "status": t.get("status"), "why": t.get("note") or "",
                        "by": t["closed"].get("by"), "d": t["closed"].get("d")}
                       for t in (eldertasks.load(data, vid).get("tasks") or []) if isinstance(t.get("closed"), dict)][:5],
            "lastDigestPath": st.get("lastDigestPath"), "lastAnswerPath": st.get("lastAnswerPath")}


def run_now(data, vid):
    """Marks the village so the service's next tick runs its elder (does not wait for it)."""
    st = state(data, vid)
    st["ask"] = True
    save_state(data, vid, st)
    return True


def last_run_texts(data, vid):
    st = state(data, vid)
    out = {}
    for k, p in (("digest", st.get("lastDigestPath")), ("answer", st.get("lastAnswerPath")), ("applied", st.get("lastAppliedPath"))):
        try:
            with open(p, encoding="utf-8") as f:
                out[k] = f.read()[:TEXT_CUT]
        except (OSError, TypeError):
            out[k] = ""
    return out


# ---- the command line ----

def _vid(s):
    return int(s) if str(s).isdigit() else s


def main(argv=None):
    import ctl
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", default=None)
    ap.add_argument("cmd", choices=("status", "digest", "run", "on", "off", "model"))
    ap.add_argument("vid", nargs="?")
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--force", action="store_true", help="--dry past the day's budget")
    a = ap.parse_args(argv)
    data = a.data or ctl.data_path()
    import village
    if a.cmd == "status":
        b = village.load(data)
        rows = [dict(status(data, v["id"]), vid=v["id"], name=v.get("name")) for v in b.get("villages") or []
                if a.vid is None or str(v["id"]) == str(a.vid)]
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0
    if a.vid is None:
        print("нужен номер деревни")
        return 2
    vid = _vid(a.vid)
    if a.cmd == "digest":
        text, _, info = build(data, vid, write=False)
        print(text)
        print("\n(разделы пропущены: %s; урезаны: %s; %d знаков)" % (info["skipped"], info["cut"], len(text)))
    elif a.cmd == "run":
        print(json.dumps(run(data, vid, dry=a.dry, force=a.force), ensure_ascii=False, indent=1))
    elif a.cmd in ("on", "off"):
        print(village.set_agent(data, vid, "elder", a.cmd == "on"))
    elif a.cmd == "model":
        print(json.dumps(set_model(data, vid, a.arg), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
