"""Stall watch (22.11.2026, the audit's stage A8, section 5.8 «цели без проверки "достижимо ли это сейчас"»).

Measured on «Проба» 19–21.11: the village goal «добыть смолы 60» in winter ate 14% of all turns, 8 of 15 day plans said
«утром к соснам за смолой», the village held 8 resin of 60 — and nothing noticed that neither a plan item nor a village
goal had moved for days. This module only notices and says it, in words, once; no model is called. What to do about it the
resident decides itself: change the way, put it off until its time (`хочу потом …`), or drop it and tell those waiting.

Two kinds of stall:
  plan        an item of the day plan that stood in the plans of >= 2 earlier days of the last 5 days a plan was written on and was done in none
              of them (a similar item marked done cuts the count: only the days after it are counted);
  elder-goal  a goal the elder gave that ended «не вышло» / «отказ» / «встала» >= 3 times in the last 3 real days
              for the whole village (claudebots/elder-goals.jsonl, written by occupation.elder_log).

Files:
  claudebots/N/brain/dayplans.jsonl   the last 30 plans the resident wrote: {"day", "at", "items": [{"text", "done"}]}
                                      (rewritten by dayplan._save: a mark «готово» lands in the same record)
  claudebots/N/brain/stall-said.json  {"day", "said": [{"kind", "text"}]} — what was said today (once a day per stall)
  claudebots/stalls.json              {"villages": {"<id>": [{"kind", "text", "who": [ids], "days": N, "last": "…"}]}, "at"}
                                      the record for the future virtual elder; nothing reads it yet.
"""
import json
import os
import re
import time

import ctl
import jsonio

HISTORY = "dayplans.jsonl"
KEEP = 30                       # plans kept per resident
WINDOW_DAYS = 5                 # earlier plan-days looked at (days a plan was written on; see _plan_day)
MIN_EARLIER = 2                 # earlier days a similar item must stand on (so today's is the third day)
STALE_DAYS = 3                  # game days after which the latest plan is no longer «the plan I am about to repeat»
REAL_BOUND = 7 * 86400          # plans older than this (real seconds) before the current one are forgotten
ELDER_LOG = "elder-goals.jsonl"
ELDER_WINDOW = 3 * 86400        # real seconds
ELDER_MIN = 3                   # failures of one goal in the window
FAIL_KINDS = ("не вышло", "отказ", "встала")        # («кончилась» is a goal ended, not failed)
STALLS = "stalls.json"
SAID = "stall-said.json"
MAX_LINES = 2                   # lines of this kind in one turn
REFRESH_EVERY = 300             # real seconds between rewrites of stalls.json from a turn

# Words of a plan item that say WHEN or HOW it is done, not WHAT: «утром», «на рассвете», «иду», «сначала», «потом». Two plans
# «утром к соснам за смолой» and «на рассвете иду к соснам, смолу искать» are one item; without these, «утром» and «иду»
# would make unlike items alike.
PLAN_STOP = set("""утром утро утра рассвет рассвете рассвета днем день дня днём вечером вечер вечера ночью ночь ночи сегодня
завтра сразу сначала затем после потом снова опять новый новое новая прежде перед пока когда сходить сходи схожу пойду
идти иду идем идём пойти пойдем пойдём дойти дойду пока надо нужно нужна нужен нужны хочу буду будет сделать сделаю
сделай делать дело дела дел пункт плана план один одно одна два три первым первое далее дальше потом либо только
всего если есть нет не без все всё всем более менее ещё еще уже свету свете светло засветло свет темно темноте темноты
темноту ходить хожу ходи выходить выхожу выходи держать держу держаться пойти вернуться вернусь вернуть вместе вдвоем
вдвоём первым первого дальше посмотреть посмотрю проверить проверю поглядеть""".split())
_PLAN_STOP_E = set(w.replace("ё", "е") for w in PLAN_STOP)

# Similarity of two items: some SENTENCE of one shares >= 2 content stems with some sentence of the other, and those are
# >= half of the smaller sentence's stems. Measured on the 90 plan items the 18 residents of «Проба» wrote 16–21.11
# (dev run: operations/audit-a8-stall/dryrun.py reads them from actions.jsonl): of the 45 pairs about resin and pines 42 are
# alike at 0.5 (44 at 0.4, 35 at 0.6), of the other 3960 pairs 79 (84 at 0.4, 57 at 0.6) — and those left are mostly one
# matter in other words («воду для кожи набрать», «медь и олово без слова …»), not strangers. Why a sentence: one item often
# holds several matters, and what repeats is one of them; why two stems at least: one common word is a topic, not an item.
# Names and times of day are not content (PLAN_STOP, capitalised words inside a sentence).
MIN_SHARED = 2
MIN_RATIO = 0.5


# ---- words ----

_WORD = re.compile(r"[A-Za-zА-Яа-яЁё0-9]+")


def _stems(text, ignore=()):
    """The content stems of an item, each once: no stop-words (soulmem's and PLAN_STOP), no proper names (a capitalised word
    inside a sentence — «с Марфой», «слово Дачантер» —, and the stems in `ignore`: the residents' names), no numbers."""
    import soulmem
    text = str(text or "")
    out = []
    for m in _WORD.finditer(text):
        w = m.group(0)
        lw = w.lower().replace("ё", "е")
        if lw in _PLAN_STOP_E or (w[:1].isupper() and not w.isupper() and _mid_sentence(text, m.start())):
            continue
        for s in soulmem.stems(w):
            if s not in out and s not in ignore:
                out.append(s)
    return out


def _mid_sentence(text, pos):
    """The word at `pos` does not open a sentence or a clause (so its capital letter marks a name)."""
    before = text[:pos].rstrip()
    return bool(before) and before[-1] not in ".!?:;—–-\n"


def _same(a, b):
    """Two stems of one word: equal, or one the start of the other («сосн» — «соснов»)."""
    return a == b or (len(a) >= 4 and len(b) >= 4 and (a.startswith(b) or b.startswith(a)))


def _shared(sa, sb):
    return sum(1 for a in sa if any(_same(a, b) for b in sb))


def _clauses(text, ignore=()):
    """An item as its sentences' stems: [[stem…], …] (an item often holds several matters: «к соснам за смолой. Пилу отдала
    Марфа. Ночью в лес не ходить»; what repeats is one of them)."""
    out = []
    for part in re.split(r"[.!?;:\n]+", str(text or "")):
        st = _stems(part, ignore)
        if st:
            out.append(st)
    return out


def similar(a, b, ignore=()):
    """The same item in other words: some sentence of one shares >= MIN_SHARED stems with some sentence of the other, and
    those are >= MIN_RATIO of the smaller sentence's stems."""
    ca, cb = _clauses(a, ignore), _clauses(b, ignore)
    for sa in ca:
        for sb in cb:
            n = _shared(sa, sb)
            if n >= MIN_SHARED and n / float(min(len(sa), len(sb))) >= MIN_RATIO:
                return True
    return False


# ---- the plans' history ----

def _tmp(path):
    """A temp name of this process: the service and a resident's bot.py write the same files at the same time."""
    return "%s.%d.tmp" % (path, os.getpid())


def _hist_path(data, bid):
    return os.path.join(data, "claudebots", str(bid), "brain", HISTORY)


def history(data, bid):
    """The resident's recorded plans, oldest first."""
    out = []
    try:
        with open(_hist_path(data, bid), encoding="utf-8") as f:
            for ln in f:
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(r, dict) and isinstance(r.get("items"), list) and r.get("day") is not None:
                    out.append(r)
    except OSError:
        pass
    return out


def record(data, bid, pl):
    """A plan was written or changed (dayplan._save): the same plan (its `at`) is replaced in the history, a new one is
    appended; the last KEEP stay. Never raises: a plan must be saved whatever happens here."""
    try:
        if not isinstance(pl, dict) or not pl.get("items"):
            return
        rows = [r for r in history(data, bid) if r.get("at") != pl.get("at")]
        rows.append({"day": pl.get("day"), "at": pl.get("at"),
                     "items": [{"text": str(it.get("text", ""))[:200], "done": bool(it.get("done"))} for it in pl["items"]]})
        rows = rows[-KEEP:]
        jsonio.write_text(_hist_path(data, bid), "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    except Exception:      # noqa: BLE001
        pass


# ---- a plan item that stands for days ----

def _plan_day(r):
    """The day a plan belongs to: (game day, real date it was written). The game stands still while the server is empty, so
    two evenings of play may carry one game-day number — a resident's day is one session, not the game's midnight."""
    at = r.get("at")
    return (int(r["day"]), time.strftime("%Y-%m-%d", time.localtime(at)) if isinstance(at, (int, float)) else "")


def plan_stalls(entries, today, ignore=()):
    """The stalled items of the resident's latest plan (today's, or in the morning before it is written, the last one of
    the day before): [{"text", "days"}], `days` = the count of days the item stands (the earlier ones + this)."""
    rows = [r for r in entries if isinstance(r.get("day"), (int, float)) and isinstance(r.get("items"), list)]
    if not rows:
        return []
    rows.sort(key=lambda r: (r["day"], r.get("at") or 0))
    cur = rows[-1]
    if int(cur["day"]) < int(today) - STALE_DAYS or int(cur["day"]) > int(today):      # an old plan says nothing of today
        return []
    cur_day, cur_at = _plan_day(cur), cur.get("at")
    by_day = {}
    for r in rows:
        d = _plan_day(r)
        if d < cur_day and (not isinstance(cur_at, (int, float)) or not isinstance(r.get("at"), (int, float))
                            or cur_at - r["at"] <= REAL_BOUND):
            by_day.setdefault(d, []).append(r)
    earlier = sorted(by_day, reverse=True)[:WINDOW_DAYS]            # the last WINDOW_DAYS days a plan was written on
    out = []
    for it in cur["items"]:
        text = str(it.get("text") or "")
        if it.get("done") or not text.strip():
            continue
        if any(similar(text, o["text"], ignore) for o in out):
            continue
        n = 0
        for d in earlier:                                            # the day before first
            seen = [x for r in by_day[d] for x in r["items"] if similar(text, str(x.get("text") or ""), ignore)]
            if not seen:
                continue
            if any(x.get("done") for x in seen):             # done once: the stall starts over from the days after it
                break
            n += 1
        if n >= MIN_EARLIER:
            out.append({"text": text.strip(), "days": n + 1})
    return out


# ---- a goal of the elder that keeps failing ----

def _goal_key(goal):
    """«кремень ×24» and «кремень ×32» are one goal."""
    return re.sub(r"\s*[×x*]\s*\d+\s*$", "", str(goal or "").strip().lower())


def _villages(data):
    """{bot id (str): village id (str)} from the board, or {} (all in one village «0»)."""
    try:
        import village
        b = village.load(data)
        return {str(k): str(village.place_of(b, k) or "0") for k in b["members"] if str(k).isdigit()}
    except Exception:      # noqa: BLE001
        return {}


def _by_reason(rows):
    """One goal's failures in clusters of the SAME failure: «стройка» is a kind of work, and seven failures of it for seven
    different reasons (no boards, a refused order, a wolf near) are not one stall. A row joins the first cluster holding a
    row whose reason is alike (the plan items' stem rule, `similar`); a row with no reason stands alone."""
    clusters = []
    for r in rows:
        why = str(r.get("why") or "")
        for c in clusters:
            if why.strip() and any(similar(why, str(o.get("why") or "")) for o in c):
                c.append(r)
                break
        else:
            clusters.append([r])
    return clusters


def elder_stalls(data, now=None, rows=None):
    """{village id: [{"goal", "count", "who", "days", "last"}]}: goals that failed >= ELDER_MIN times in the last 3 real days
    for one and the same reason (a cluster of alike reasons, `_by_reason`)."""
    now = time.time() if now is None else now
    if rows is None:
        rows = []
        try:
            with open(os.path.join(data, "claudebots", ELDER_LOG), encoding="utf-8") as f:
                for ln in f.readlines()[-2000:]:
                    try:
                        rows.append(json.loads(ln))
                    except ValueError:
                        pass
        except OSError:
            return {}
    home = _villages(data)
    groups = {}
    for r in rows:
        if not isinstance(r, dict) or r.get("kind") not in FAIL_KINDS or now - float(r.get("t") or 0) > ELDER_WINDOW:
            continue
        key = _goal_key(r.get("goal"))
        if not key:
            continue
        vid = home.get(str(r.get("bot")), "0")
        groups.setdefault((vid, key), []).append(r)
    out = {}
    for (vid, key), g in groups.items():
        g.sort(key=lambda r: r.get("t") or 0)
        for c in _by_reason(g):
            if len(c) < ELDER_MIN:
                continue
            out.setdefault(vid, []).append({
                "goal": str(c[-1].get("goal") or key), "count": len(c),
                "who": sorted({int(r["bot"]) for r in c if str(r.get("bot", "")).lstrip("-").isdigit()}),
                "days": len({int((r.get("t") or 0) // 86400) for r in c}),
                "last": str(c[-1].get("why") or "").strip()[:200]})
    for v in out.values():
        v.sort(key=lambda s: -s["count"])
    return out


# ---- what the resident is told ----

def _said_path(data, bid):
    return os.path.join(data, "claudebots", str(bid), "brain", SAID)


def _clip(text, n=90):
    t = " ".join(str(text).split())
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def _ordinal(n):
    return {2: "второй", 3: "третий", 4: "четвёртый", 5: "пятый", 6: "шестой"}.get(n, "%d-й" % n)


def plan_words(text, days):
    text = re.split(r"[.;]\s", str(text))[0]                # the first sentence names the item
    return ("Пункт «%s» ты ставишь %s день, и он не сделан. Что мешает? Смени способ, отложи до срока (`хочу потом …`) "
            "или сними — и скажи тем, кто ждёт." % (_clip(text), _ordinal(days)))


def _times(n):
    """«3 раза», «5 раз»."""
    return "%d %s" % (n, "раза" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "раз")


def goal_words(goal, count, last):
    why = _clip(last, 120).rstrip(".")
    why = (": " + why + ("" if why.endswith("…") else ".")) if why else "."
    return ("Дело деревни «%s» не вышло у вас уже %s за три дня%s Не повторяйте тем же способом: найдите другой или "
            "отложите и скажите старосте." % (_clip(goal, 60), _times(count), why))


def lines(data, bid, today=None, now=None, take=True):
    """The lines of the stall watch for this resident's turn (the morning one and the plan section's): at most MAX_LINES; a
    stall already said to it this game day is not said again (`take` writes down what is said). [] when nothing stands."""
    try:
        if today is None:
            import dayplan
            today = dayplan.game_day(data)
        now = time.time() if now is None else now
        p = _said_path(data, bid)
        said = ctl.read_json(p) or {}
        told = [x for x in (said.get("said") or [])] if said.get("day") == today else []
        found = []
        for s in sorted(plan_stalls(history(data, bid), today), key=lambda s: -s["days"]):
            found.append(("plan", s["text"], plan_words(s["text"], s["days"]), ""))
        village_id = _villages(data).get(str(bid), "0")
        for s in elder_stalls(data, now).get(village_id, []):
            if int(bid) in s["who"]:                         # the ones who tried it; the others are not blamed
                found.append(("elder-goal", s["goal"], goal_words(s["goal"], s["count"], s["last"]), s["last"]))
        out = []
        for kind, text, words, why in found:
            if len(out) >= MAX_LINES:
                break
            if any(t.get("kind") == kind and (similar(text, t.get("text", "")) if kind == "plan" else
                                              _goal_key(text) == _goal_key(t.get("text")) and similar(why, t.get("why", "")))
                   for t in told):
                continue
            out.append(words)
            told.append({"kind": kind, "text": text, "why": why})
        if out and take:
            jsonio.write(p, {"day": today, "said": told})
        if take:
            refresh(data, now)
        return out
    except Exception:      # noqa: BLE001 — a watch must never break a turn
        return []


# ---- the record for the future virtual elder ----

def scan(data, today=None, now=None):
    """{"villages": {id: [stall…]}} over all residents with a plan history and the elder's goals."""
    if today is None:
        import dayplan
        today = dayplan.game_day(data)
    now = time.time() if now is None else now
    home = _villages(data)
    villages = {}
    plans = {}
    root = os.path.join(data, "claudebots")
    try:
        names = sorted(n for n in os.listdir(root) if n.isdigit())
    except OSError:
        names = []
    for n in names:
        for s in plan_stalls(history(data, n), today):
            vid = home.get(n, "0")
            for e in plans.setdefault(vid, []):
                if similar(s["text"], e["text"]):
                    e["who"].append(int(n))
                    e["days"] = max(e["days"], s["days"])
                    break
            else:
                plans[vid].append({"kind": "plan", "text": s["text"], "who": [int(n)], "days": s["days"],
                                   "last": "стоит в планах %d дн. подряд и не отмечен сделанным" % s["days"]})
    for vid, lst in plans.items():
        villages.setdefault(vid, []).extend(lst)
    for vid, lst in elder_stalls(data, now).items():
        for s in lst:
            villages.setdefault(vid, []).append({"kind": "elder-goal", "text": s["goal"], "who": s["who"],
                                                 "days": s["days"], "last": s["last"]})
    return {"villages": villages}


def refresh(data, now=None, force=False):
    """Rewrite claudebots/stalls.json (at most once in REFRESH_EVERY seconds unless `force`). True: written."""
    try:
        now = time.time() if now is None else now
        p = os.path.join(data, "claudebots", STALLS)
        if not force:
            try:
                if now - os.path.getmtime(p) < REFRESH_EVERY:
                    return False
            except OSError:
                pass
        doc = scan(data, now=now)
        doc["at"] = round(now, 1)
        jsonio.write(p, doc)
        return True
    except Exception:      # noqa: BLE001
        return False
