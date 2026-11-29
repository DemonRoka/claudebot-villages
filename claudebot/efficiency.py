"""Эффективность жителей: на что ушло время каждого бота — по его же файлам, без модели и только на чтение.

12.10: «Эффективность важна, игроки к ней стремятся: зачем носить маленький инвентарь, если можно сделать
сумки из рогоза, потом кожаные рюкзаки и т. д. — больше переносить за раз, меньше ходить туда-сюда». The village's
purpose (village.py, aims "efficiency") says it is measured; the overseer (overseer.py) shows this per bot.

    python claudebot/efficiency.py [--data PATH] [--window H] [bot | all] [--json]

How it is reckoned (approximately, from claudebots/N/events.jsonl and state.json of the bot):
- an order runs from its «started» (else «accepted») event to its end (done, failed, stopped); orders that end «ok»
  (find, stock, say, scan…) are questions answered at once and take no time; «rejected» ones never ran;
- a chain (seq) is cut by its progress lines «…: step k of n: <verb>»: a step runs till the next step or the chain's
  end (the time before the first step line goes to the first step);
- that time goes to one of:
    walk — goto, come, travel, climb, unstuck (as orders or as steps of a chain);
    rest — sleep, rest (the night, sitting by the fire);  wait — wait, follow (standing for a hand-over, going along
    with a player: not the bot's own walking);
    work — everything else. The walk INSIDE a work (to the tree, to the chest, to the bed) is counted as work: the mod
    does not say how long it walked there, so «ходьба» is a lower bound;
- idle — the time the bot was there and ran no order (strolls included);
- «there» = the window less the time the server was down (from the bot's last event before «server started» to it;
  from the state's last write to now when the state is old) and less the time the body was out of the world (despawn →
  place/spawn; not in the world now — since its last event);
- «приказы ходьбы» in the line is walk ÷ (walk + work): of the time at work, how much went into walking orders;
  «простой» is idle ÷ the time there; «сон» is rest ÷ the time there;
- «в движении» — the real walking, inside work orders too: the overseer's clock (overseer.py _track, every ~20 s while
  the overseer is on) writes each bot's position to claudebots/overseer/trace.jsonl; the share of the sampled time
  in which the bot moved more than 2 m between two samples, and the straight-line metres an hour (a lower bound of the
  path). Shown only with 10 minutes of samples in the window;
- a trip to a store — a run of take/store orders or steps in a row (the skills restock, putaway and the routine's chains
  are made of them) in which something was taken or put: one walk to a store and back (refusals on the spot and «no
  path» are failures, not trips). «за ходку» — the things taken or put in such a run (from «took X xN», «put N items»);
- «туда-обратно» — the same thing taken from a store (took X) and put back (the routine's «на склад: X» chains) at least
  3 times each in the window: walking for nothing (11.10 18–20 h Ждана took dry grass 65 times and put it back 40);
- «сумка полна» — orders that reported «my bag is full» (as progress or in their result; not «their bag is full»);
- failures — failed orders, and chains whose every step failed or was skipped; «hard» ones are not the benign kinds
  (nothing ripe, not idle, the server restarted, the area loading);
- the bag: its places from the latest state (the mod's backpack size − 4 = the bag's places with the bags worn; else
  16 + the bags in the gear), taken = places with something in them; four places for bags (two on the body, two packs).
"""
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ctl  # noqa: E402

WINDOW_H = 2.0              # hours looked back by default
LOOKBACK = 3600             # seconds before the window read too: an order begun before it and ended inside
TAIL_BYTES = 3_000_000      # how much of a big events file is read back
STALE = 60                  # a state older than this: the server is not writing it
BASE_PLACES = 16            # the bag of a bare body (the mod's BagSize, as a player's hotbar and pockets)
HOLDERS = 4                 # places for bags: two on the body (gear 17-18), two packs (claudebotPacks)
# Places a worn bag adds, as the mod counts them (Forestry.cs BagSlotsOf: attributes.backpack.quantitySlots of the item;
# game 1.22 itemtypes/wearable/bag/*.json). The first prefix that fits counts (miningbagsturdy before miningbag).
BAG_PLACES = (("basket-", 3), ("hunterbackpack", 4), ("linensack", 5), ("backpack-normal", 6), ("backpack-sturdy", 8),
              ("miningbagsturdy", 14), ("miningbag", 12), ("quiver", 10), ("glider", 2))
BAG_RU = {"basket-normal-reed": "корзина из рогоза", "basket-normal-papyrus": "корзина из папируса",
          "hunterbackpack": "охотничий рюкзак", "linensack": "льняной мешок", "backpack-normal": "кожаный рюкзак",
          "backpack-sturdy": "крепкий рюкзак", "miningbag": "рудничная сумка", "miningbagsturdy": "крепкая рудничная сумка",
          "quiver": "колчан", "glider": "планер"}
# A player's places of these take only some things (storageFlags of the game: ore and nuggets, arrows); the bot's bag is
# one general inventory (Forestry.cs ResizeBag), so for a bot they are places like any other.
BAG_ONLY = {"miningbag": "у игрока — только руда", "quiver": "у игрока — только стрелы"}

WALK = {"goto", "come", "travel", "climb", "unstuck"}
WALK_FAILS, WALK_FAIL_SHARE = 4, 0.34      # walks that did not get there: this many and over a third of them (a flag)
REST = {"sleep", "rest"}
WAIT = {"wait", "follow"}
TRIP = {"take", "store"}
STEP = re.compile(r"step (\d+) of (\d+): ([a-z]+)\s*$")
FULL = re.compile(r"\bmy bag is full|\bno room in my bag", re.I)
BENIGN = re.compile(r"nothing ripe|nothing to (?:forage|harvest|eat|do|sow|pick)|^not idle|another order is already "
                    r"running|server restarted|were there already|not loaded|loading it now", re.I)
TOOK = re.compile(r"took (\S+?)(?: x(\d+))? from")
GATHERED = re.compile(r"(?:\bgot |picked up \d+ |crafted \d+ |formed )([a-z][a-z0-9-]*[a-z0-9])")
PUT = re.compile(r"put (\d+) items? into")
TOOK_AT = re.compile(r"took \S+?(?: x\d+)? from (-?\d+) (-?\d+) (-?\d+)")
PUT_AT = re.compile(r"put \d+ items? into the container at (-?\d+) (-?\d+) (-?\d+)")

BACK_N = 3                  # the same thing taken from a store and put back this many times each: «туда-обратно»
TRACE_BYTES = 4_000_000     # how much of the overseer's trace is read back
MOVE_M = 2.0                # moved farther than this between two samples of the trace: it was walking

# When the overseer marks a bot of a village that measures efficiency (overseer.py, notable "ineff"). Calibrated on the
# live 11.10 (09–23 h, 37 windows of 2 h): trips to a store 3–42 an hour (median ~12), walking orders 8–65 % of the
# time at work (median ~30 %), «my bag is full» in 8 windows of 37 (up to 24: Тихон's logs at noon).
WALK_HIGH = 0.45            # of the time at work, this much in walking orders
MOVING_HIGH = 0.6           # of the traced time, this much on the move
TRIPS_HIGH = 20.0           # trips to a store an hour
FULL_HIGH = 3               # orders that ran into a full bag in the window
MIN_ACTIVE_MIN = 30         # minutes at work (walk + work) before shares are judged


# ---- reading ----

def _tail_lines(path, max_bytes):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            start = max(0, size - max_bytes)
            f.seek(start)
            raw = f.read()
    except OSError:
        return []
    lines = raw.decode("utf-8", "replace").splitlines()
    return lines[1:] if start > 0 else lines


def _events(path, since, until):
    out = []
    for line in _tail_lines(path, TAIL_BYTES):
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        try:
            t = float(e.get("t") or 0)
        except (TypeError, ValueError):
            continue
        if since <= t <= until:
            e["t"] = t
            out.append(e)
    out.sort(key=lambda e: (e["t"], e.get("seq") or 0))
    return out


def entries(data):
    d = ctl.read_json(os.path.join(data, "claudebots", "bots.json")) or {}
    return [b for b in d.get("bots") or [] if isinstance(b, dict) and b.get("id") is not None and not b.get("removing")]


def entry_of(data, bot):
    return next((b for b in entries(data) if int(b["id"]) == int(bot)), {"id": int(bot), "name": str(bot)})


def _state(data, e):
    path = e.get("state") or "claudebots/%s/state.json" % e["id"]
    return ctl.read_json(os.path.join(data, *path.split("/"))) or {}


def _events_path(data, e):
    path = e.get("events") or "claudebots/%s/events.jsonl" % e["id"]
    return os.path.join(data, *path.split("/"))


# ---- the bag ----

def bag_places(code):
    """Places a worn bag of this code adds (0: not a bag)."""
    c = str(code or "").split(":")[-1]
    return next((n for pre, n in BAG_PLACES if c.startswith(pre)), 0)


def bag_name(code):
    c = str(code or "").split(":")[-1]
    return BAG_RU.get(c) or next((BAG_RU[k] for k in BAG_RU if c.startswith(k)), c)


def worn(body):
    """The bags worn, place by place, as the mod reports them: its record of the bot's inventory «backpack», slots 0-3 =
    the places for bags (gear 17-18, then the two packs), as a player's. [{"i", "code", "name", "places"}], [] when none
    or no such record (an older state)."""
    bp = ((body or {}).get("inv") or {}).get("backpack") or {}
    out = []
    for s in bp.get("slots") or []:
        if isinstance(s, dict) and isinstance(s.get("i"), int) and 0 <= s["i"] < HOLDERS and s.get("code"):
            code = str(s["code"]).split(":")[-1]
            x = {"i": s["i"], "code": code, "name": bag_name(code) if bag_name(code) != code else s.get("name") or code,
                 "game": s.get("name") or code, "places": bag_places(code)}     # game: its name in the game's language
            only = next((v for k, v in BAG_ONLY.items() if code.startswith(k)), None)
            if only:
                x["only"] = only
            out.append(x)
    return sorted(out, key=lambda x: x["i"])


def capacity(body):
    """The bag of a body in the state: {"cap", "base", "bags": [[code, places]], "holders": free places for bags,
    "used", "fill", "worn": worn(body)} — or None when the bot is not in the world. "cap" is the mod's own count (its
    backpack size − 4); a worn bag the table does not know gets the places that count leaves (14.10)."""
    if not body:
        return None
    on = worn(body)
    bags = [[x["code"], x["places"]] for x in on] or [[str(g), bag_places(g)] for g in body.get("gear") or [] if bag_places(g)]
    size = (((body.get("inv") or {}).get("backpack") or {}).get("size"))
    exact = isinstance(size, (int, float)) and size > 4
    cap = int(size) - 4 if exact else BASE_PLACES + sum(n for _, n in bags)
    unknown = [b for b in bags if not b[1]]
    if exact and len(unknown) == 1:
        unknown[0][1] = max(0, cap - BASE_PLACES - sum(n for _, n in bags))
        for x in on:
            if x["code"] == unknown[0][0] and not x["places"]:
                x["places"] = unknown[0][1]
    used = sum(1 for i in body.get("bag") or [] if isinstance(i, dict) and i.get("code"))
    return {"cap": cap, "base": BASE_PLACES, "bags": bags, "holders": max(0, HOLDERS - len(bags)), "used": used,
            "fill": round(used / cap, 2) if cap else None, "worn": on}


def capacity_text(c):
    """«19 мест (16 + корзина из рогоза 3)»."""
    if not c:
        return "не в мире"
    return "%d мест (%d%s)" % (c["cap"], c["base"], "".join(" + %s %d" % (bag_name(code), n) for code, n in c["bags"]))


def bag_brief(c):
    """For the agent's status (14.10: the bots should see how many bags they wear and of what kind):
    «свободно 11 мест, занято 12 из 23: 16 своих + охотничий рюкзак 4 + корзина из рогоза 3; надеть можно ещё 2 сумки».
    The free places come first and a full bag says so outright (17.10 e200: «занято 16 из 16 …; мест под сумки свободно
    4 из 4» — Твердислав read «свободно» as his bag and told Вышата «сумка свободна, приму»; the axe failed twice)."""
    if not c:
        return "не в мире"
    kinds = {}                                  # the same bags together: «корзина из рогоза ×3 по 3»
    for code, n in c["bags"]:
        kinds.setdefault((bag_name(code), n), []).append(code)
    bags = "".join(" + %s %d" % (name, n) if len(codes) == 1 else " + %s ×%d по %d" % (name, len(codes), n)
                   for (name, n), codes in kinds.items()) if c["bags"] else ", сумок не надето"
    free = max(0, c["cap"] - c["used"])
    # 17.10 e200: with no store in the village Твердислав promised «приткну траву к стене» — stash leans tools only.
    head = ("ПОЛНА, свободных мест 0 — ничего не возьмёшь и не примешь от соседа, пока не освободишь место: storeall "
            "(на склады); складов нет — give соседу, брёвна поставить блоками "
            "(build what=<код> cells=[[x,y,z]]) или drop; stash к стене — только инструменты"
            if free == 0 else "свободно %d мест%s" % (free, " — почти полна" if free <= 2 else ""))
    return "%s; занято %d из %d: %d своих%s; надеть можно ещё %d сумки" % (head, c["used"], c["cap"], c["base"], bags,
                                                                         c["holders"])


# ---- the time ----

def _merge(iv):
    out = []
    for a, b in sorted(x for x in iv if x[1] > x[0]):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _minus(iv, cut):
    cut = _merge(cut)
    res = []
    for a, b in _merge(iv):
        cur = a
        for c, d in cut:
            if d <= cur or c >= b:
                continue
            if c > cur:
                res.append([cur, c])
            cur = max(cur, d)
            if cur >= b:
                break
        if cur < b:
            res.append([cur, b])
    return res


def _len(iv):
    return sum(b - a for a, b in _merge(iv))


def _clip(iv, lo, hi):
    return [[max(a, lo), min(b, hi)] for a, b in iv if min(b, hi) > max(a, lo)]


def category(verb):
    v = str(verb or "")
    if v in WALK:
        return "walk"
    if v in REST:
        return "rest"
    if v in WAIT:
        return "wait"
    return "work"


def _orders(evs):
    """The orders seen in the events, in the order they began: [{id, do, start, end, state, msg, steps, full}]."""
    by, order = {}, []
    for e in evs:
        if e.get("type") != "task" or not e.get("id"):
            continue
        oid = str(e["id"])
        rec = by.get(oid)
        if rec is None:
            rec = by[oid] = {"id": oid, "do": e.get("do"), "start": None, "accepted": None, "end": None, "state": None,
                             "msg": "", "steps": [], "full": False, "first": e["t"]}
            order.append(rec)
        st = e.get("state")
        msg = str(e.get("msg") or "")
        if st == "accepted":
            rec["accepted"] = rec["accepted"] or e["t"]
        elif st == "started":
            rec["start"] = rec["start"] or e["t"]
        elif st == "progress":
            m = STEP.search(msg)
            if m:
                rec["steps"].append((e["t"], int(m.group(1)), m.group(3)))
            if FULL.search(msg):
                rec["full"] = True
        elif st in ("done", "failed", "rejected", "stopped", "ok"):
            rec.update(end=e["t"], state=st, msg=msg)
            if FULL.search(msg.split("; bag:")[0]):
                rec["full"] = True
    for rec in order:
        # (no «started» nor «accepted»: it began before the events read — from its first line seen; an order refused at
        # once has only its end, and takes no time)
        rec["start"] = rec["start"] or rec["accepted"] or rec["first"]
    order.sort(key=lambda r: r["start"])
    return order


def _step_verbs(rec):
    """The verbs of a chain's steps: from its result («1.goto: … | 2.take: …»), else from its progress lines."""
    found = re.findall(r"(?:^|\| ?)(?:[^|]*?: )?(\d+)\.([a-z]+): ", rec.get("msg") or "")
    if found:
        return [v for _, v in sorted(((int(k), v) for k, v in found), key=lambda kv: kv[0])]
    return [v for _, _, v in rec["steps"]]


def _step_results(rec):
    """{step number: its part of a chain's result}."""
    out = {}
    for part in (rec.get("msg") or "").split(" | "):
        m = re.search(r"(\d+)\.([a-z]+): (.*)$", part)
        if m:
            out[int(m.group(1))] = m.group(3)
    return out


def _failed(rec):
    if rec["state"] in ("failed", "rejected"):
        return True
    if rec["state"] == "done" and rec["do"] == "seq":
        steps = re.findall(r"\d+\.[a-z]+: (\w+)", rec["msg"] or "")
        return bool(steps) and all(x in ("skipped", "FAILED") for x in steps)
    return False


def _moved(text):
    """Things taken or put by one step or order (its result text)."""
    n = sum(int(m.group(2) or 1) for m in TOOK.finditer(text or ""))
    n += sum(int(m.group(1)) for m in PUT.finditer(text or ""))
    return n


def summary(data, bot, window_h=WINDOW_H, now=None):
    """The bot's efficiency over the last window_h hours (see the module's help for how): a dict."""
    now = time.time() if now is None else now
    since = now - window_h * 3600
    tl = timeline(data, bot, since, now)
    e, body, fresh, evs = tl["entry"], tl["body"], tl["fresh"], tl["events"]
    gone, there, orders, cut_segs = tl["gone"], tl["there"], tl["orders"], tl["segs"]
    there_s = _len(there)
    out = {"bot": int(e["id"]), "name": e.get("name") or str(e["id"]), "window_h": window_h, "from": round(since),
           "to": round(now), "fresh": fresh, "inWorld": bool(body) and fresh}
    per = {cat: _len(_minus(_clip([[a, b] for a, b, c in cut_segs if c == cat], since, now), gone))
           for cat in ("walk", "work", "rest", "wait")}
    busy = _len(_minus(_clip([[a, b] for a, b, _ in cut_segs], since, now), gone))
    idle = max(0.0, there_s - busy)
    return _summary_rest(data, e, body, evs, orders, since, now, gone, there_s, per, idle, out)


def timeline(data, bot, since, now):
    """The bot's time from since to now (see the module's help): when it was there (not gone: the server down, the body
    out of the world) and its orders cut into [start, end, walk|work|rest|wait] segments, never counted twice."""
    e = entry_of(data, bot)
    st = _state(data, e)
    body = st.get("bot") or {}
    fresh = now - float(st.get("ts") or 0) <= STALE
    evs = _events(_events_path(data, e), since - LOOKBACK, now)

    # when it was not there: the server down, the body out of the world
    gone = []
    last_t = None
    out_since = None
    for ev in evs:
        if ev.get("type") == "bot" and str(ev.get("msg") or "").startswith("server started"):
            if last_t is not None and ev["t"] - last_t > 120:
                gone.append([last_t, ev["t"]])
        if ev.get("type") == "task" and ev.get("state") == "ok":
            if ev.get("do") == "despawn":
                out_since = ev["t"]
            elif ev.get("do") in ("place", "spawn") and out_since is not None:
                gone.append([out_since, ev["t"]])
                out_since = None
        last_t = ev["t"]
    if out_since is not None:
        gone.append([out_since, now])
    if not fresh:
        gone.append([max(float(st.get("ts") or 0), since), now])
    elif not body:
        gone.append([last_t if last_t is not None and last_t > since else since, now])
    window = [[since, now]]
    there = _minus(window, gone)

    # the orders' time, cut into walk / rest / wait / work, never counted twice
    orders = _orders(evs)
    current = str(body.get("task") or "").split(":")[0].split()
    current = current[1] if len(current) > 1 else None
    segs = []
    for i, rec in enumerate(orders):
        if rec["state"] in ("ok", "rejected"):
            continue
        a = rec["start"]
        b = rec["end"]
        if b is None:
            nxt = next((r["start"] for r in orders[i + 1:]), None)
            b = now if rec["id"] == current else (nxt if nxt is not None else a)
        if rec["do"] == "seq" and rec["steps"]:
            steps = sorted(rec["steps"])
            for j, (t, _, verb) in enumerate(steps):
                sa = a if j == 0 else t
                sb = steps[j + 1][0] if j + 1 < len(steps) else b
                segs.append([sa, sb, category(verb)])
        else:
            segs.append([a, b, category(rec["do"])])
    segs.sort(key=lambda s: s[0])
    cut_segs, edge = [], None
    for a, b, cat in segs:
        if edge is not None and a < edge:
            a = edge
        if b > a:
            cut_segs.append([a, b, cat])
            edge = b if edge is None else max(edge, b)
    return {"entry": e, "state": st, "body": body, "fresh": fresh, "events": evs, "gone": gone, "there": there,
            "orders": orders, "segs": cut_segs}


def _summary_rest(data, e, body, evs, orders, since, now, gone, there_s, per, idle, out):
    """summary() after the timeline: trips, failures, walks, the trace, the bag."""
    active = per["walk"] + per["work"]
    hours = max(there_s / 3600.0, 0.25)

    # trips to a store: runs of take/store, as orders and as chains' steps, in time order
    trips, moved, run, counted = 0, 0, False, False
    fails = hard = full = 0
    count = 0
    taken, stored, source = {}, {}, {}
    took_at = {}            # {code: {container pos}} the containers a thing was taken from in the window
    for rec in orders:
        at = rec["end"] or rec["start"] or 0
        inside = since <= at <= now
        if rec["state"] in ("ok", "rejected"):
            if rec["state"] == "rejected" and inside:
                fails += 1
                hard += 0 if BENIGN.search(rec["msg"] or "") else 1
            continue
        if inside:
            count += 1
            if rec["full"]:
                full += 1
            if _failed(rec):
                fails += 1
                hard += 0 if BENIGN.search(rec["msg"] or "") else 1
            # back and forth: the same thing taken from a store and put back (the routine's «взять X» / «на склад: X»)
            # What was dug, picked up or made since its last take is new, not the taken thing carried back (16.11 «Проба»
            # e170: Ярополк took clay for his cobblestones ×9 and carried the clay of the board's digging ×4 — «×9/×4»)
            for m in GATHERED.finditer(rec["msg"] or ""):
                source[_stem(m.group(1))] = "gather"
            label = re.match(r"^на склад: (.+?): \d+\.[a-z]+: ", rec["msg"] or "")
            put_at = {m.groups() for m in PUT_AT.finditer(rec["msg"] or "")}
            for code in (label.group(1).split(", ") if label else ()):
                code = _stem(code.strip().lstrip("="))
                if source.get(code) != "gather":
                    # Put into another container than the one it was taken from: carried on, not back (15.11 «Проба» e227:
                    # Ярополк's 128 turnips from the basket in the cellar's old doorway into the cellar's vessels, 32 a
                    # trip — «туда-обратно ×4/×3» while the basket emptied).
                    if put_at and took_at.get(code) and not (put_at & took_at[code]):
                        continue
                    stored[code] = stored.get(code, 0) + 1
        verbs = _step_verbs(rec) if rec["do"] == "seq" else [rec["do"]]
        results = _step_results(rec) if rec["do"] == "seq" else {}
        for k, verb in enumerate(verbs, 1):
            if verb in ("say", "emote", "look"):
                continue
            if verb in TRIP:
                if not run:
                    run, counted = True, False
                if inside:
                    text = results.get(k) if rec["do"] == "seq" else (rec["msg"] or "").split("; bag:")[0]
                    got = _moved(text)
                    moved += got
                    if got and not counted:     # (a store reached: a refusal on the spot or no path is no trip)
                        trips += 1
                        counted = True
                    # (not the stores' order: a take there is a move from a chest into a crate — 14.10 Тихон's sorting of
                    # the pine logs read as «туда-обратно ×10/×4»)
                    if verb == "take" and not (rec["msg"] or "").startswith("порядок на складе"):
                        for m in TOOK.finditer(text or ""):
                            code = _stem(m.group(1).lstrip("="))
                            taken[code] = taken.get(code, 0) + 1
                            source[code] = "take"
                            at = TOOK_AT.match(text or "", m.start())
                            if at:
                                took_at.setdefault(code, set()).add(at.groups())
            else:
                run = False
    back = sorted(((c, n, stored[c]) for c, n in taken.items() if n >= BACK_N and stored.get(c, 0) >= BACK_N),
                  key=lambda x: -(x[1] + x[2]))

    # Walks that did not get there (12.10: the overseer missed it — half of Ждана's long walks broke): goto
    # orders and the chains of hops (travel «иду перегонами», go «иду: …»), the restarts and refusals left out.
    walks = walk_fails = 0
    for ev in evs:
        if ev.get("t", 0) < since or ev.get("type") != "task" or ev.get("state") not in ("done", "failed"):
            continue
        msg = str(ev.get("msg") or "")
        if not (ev.get("do") == "goto" or (ev.get("do") == "seq" and re.match(r"(иду перегонами|иду: )", msg))):
            continue
        if "interrupted" in msg or msg.startswith("not idle"):
            continue
        walks += 1
        walk_fails += ev.get("state") == "failed"

    # moving: the overseer's trace of positions (claudebots/overseer/trace.jsonl, every ~20 s while the panel runs)
    mv = moving(data, int(e["id"]), since, now, gone)
    out.update(there_h=round(there_s / 3600.0, 2), orders=count,
               walk_min=round(per["walk"] / 60), work_min=round(per["work"] / 60), rest_min=round(per["rest"] / 60),
               wait_min=round(per["wait"] / 60), idle_min=round(idle / 60),
               walk_share=round(per["walk"] / active, 2) if active >= 60 else None,
               idle_share=round(idle / there_s, 2) if there_s >= 600 else None,
               rest_share=round(per["rest"] / there_s, 2) if there_s >= 600 else None,
               trips=trips, trips_h=round(trips / hours, 1) if there_s >= 600 else None,
               per_trip=round(moved / trips, 1) if trips and moved else None,
               bag_full=full, fails=fails, hard_fails=hard, fails_h=round(hard / hours, 1) if there_s >= 600 else None,
               back=[[c, t, s] for c, t, s in back[:3]], moving=mv, walks=walks, walk_fails=walk_fails)
    out["bag"] = capacity(body) if body else None
    return out


def _stem(code):
    """A code as the routine's labels name it (drygrass, log-placed-pine; the took-line may add the turning)."""
    return re.sub(r"-(ud|ns|we|north|east|south|west|free)$", "", code)


def trace_path(data):
    return os.path.join(data, "claudebots", "overseer", "trace.jsonl")


def moving(data, bot, since, now, gone=()):
    """From the overseer's trace of positions: {"share": of the sampled time the bot moved more than MOVE_M between two
    samples, "km_h": straight-line metres between samples an hour (a lower bound of the path), "samples"} — or None when
    the trace has under 10 minutes of this bot in the window (the panel was not running the overseer's clock)."""
    pts = []
    for line in _tail_lines(trace_path(data), TRACE_BYTES):
        try:
            r = json.loads(line)
            t = float(r["t"])
        except (ValueError, KeyError, TypeError):
            continue
        if since <= t <= now:
            p = (r.get("b") or {}).get(str(bot))
            if isinstance(p, list) and len(p) >= 3:
                pts.append((t, p))
    pts.sort(key=lambda x: x[0])
    gone = _merge([list(g) for g in gone])
    total = move_t = dist = 0.0
    for (t1, p1), (t2, p2) in zip(pts, pts[1:]):
        dt = t2 - t1
        if dt <= 0 or dt > 90 or any(a < t2 and t1 < b for a, b in gone):
            continue
        d = ((p2[0] - p1[0]) ** 2 + (p2[2] - p1[2]) ** 2) ** 0.5
        total += dt
        dist += d
        if d >= MOVE_M:
            move_t += dt
    if total < 600:
        return None
    return {"share": round(move_t / total, 2), "km_h": round(dist / 1000 / (total / 3600), 2), "samples": len(pts)}


def flags(s):
    """What stands out against an efficient village (Russian words; [] — nothing)."""
    out = []
    if not s or not s.get("there_h"):
        return out
    mv = s.get("moving")
    if mv and mv["share"] >= MOVING_HIGH:
        out.append("в движении %d%% времени" % round(100 * mv["share"]))
    elif s.get("walk_share") is not None and s["walk_share"] >= WALK_HIGH and s["walk_min"] + s["work_min"] >= MIN_ACTIVE_MIN:
        out.append("много ходьбы %d%%" % round(100 * s["walk_share"]))
    if s.get("trips_h") is not None and s["trips_h"] >= TRIPS_HIGH:
        out.append("часто на склад %s/ч" % _num(s["trips_h"]))
    for code, t, n in s.get("back") or []:
        out.append("туда-обратно: %s (взял ×%d, убрал ×%d)" % (code, t, n))
        break
    if s.get("bag_full", 0) >= FULL_HIGH:
        out.append("сумка полна ×%d" % s["bag_full"])
    if s.get("walk_fails", 0) >= WALK_FAILS and s["walk_fails"] > WALK_FAIL_SHARE * max(1, s.get("walks", 0)):
        out.append("не дошёл ×%d из %d" % (s["walk_fails"], s["walks"]))
    return out


def _num(v):
    return ("%d" % v) if float(v).is_integer() else ("%.1f" % v).replace(".", ",")


def _pct(v):
    return "%d%%" % round(100 * v)


def compact(s):
    """One short line (the overseer's report): «на ходу 38% · без приказа 12% · склад 5/ч (≈9 за раз) · сумка 19 (16+3) 79% · …»."""
    if not s.get("there_h"):
        return "нет данных: не было в мире за %s ч" % _num(s["window_h"])
    bits = []
    if s.get("moving"):
        bits.append("на ходу %s (%s км/ч)" % (_pct(s["moving"]["share"]), _num(s["moving"]["km_h"])))
    elif s.get("walk_share") is not None:
        bits.append("ходьба %s" % _pct(s["walk_share"]))
    if s.get("idle_share") is not None:
        # (без приказа — и прогулки: «на ходу» и «без приказа» пересекаются, вместе бывает больше 100 %; обзор панели № 10)
        bits.append("без приказа %s" % _pct(s["idle_share"]))
    if s.get("trips_h") is not None:
        bits.append("склад %s/ч%s" % (_num(s["trips_h"]), " (≈%s за раз)" % _num(s["per_trip"]) if s.get("per_trip") else ""))
    c = s.get("bag")
    if c:
        bits.append("сумка %d (%d%s) %s" % (c["cap"], c["base"], "".join("+%d" % n for _, n in c["bags"]),
                                            _pct(c["fill"] or 0)))
    if s.get("bag_full"):
        bits.append("полна ×%d" % s["bag_full"])
    for code, t, n in (s.get("back") or [])[:1]:
        bits.append("туда-обратно %s ×%d/×%d" % (code, t, n))
    if s.get("fails_h"):
        bits.append("неудач %s/ч" % _num(s["fails_h"]))
    return " · ".join(bits) or "дел не было"


def line(data, bot, window_h=WINDOW_H, now=None, s=None):
    """The bot's efficiency as one Russian line."""
    s = s or summary(data, bot, window_h, now)
    head = "Эффективность %s за %s ч" % (s["name"], _num(window_h))
    if not s.get("there_h"):
        return head + ": нет данных — не было в мире"
    parts = []
    import minework
    mining = minework.report(data, bot, window_h, now)
    if mining:
        parts.append(mining)
    if s.get("moving"):
        parts.append("на ходу %s времени — любой ходьбой, и прогулками (≈%s км/ч по прямой)" % (_pct(s["moving"]["share"]), _num(s["moving"]["km_h"])))
    if s.get("walk_share") is not None:
        parts.append("приказы ходьбы %s времени дела (%d мин из %d)" % (_pct(s["walk_share"]), s["walk_min"],
                                                                      s["walk_min"] + s["work_min"]))
    if s.get("idle_share") is not None:
        parts.append("без приказа %s (прогулки тоже)" % _pct(s["idle_share"]))
    if s.get("rest_share"):
        parts.append("сон и отдых %s" % _pct(s["rest_share"]))
    if s.get("trips_h") is not None:
        parts.append("на склад %s ходок/ч%s" % (_num(s["trips_h"]), ", ≈%s вещей за ходку" % _num(s["per_trip"]) if s.get("per_trip") else ""))
    if s.get("bag_full"):
        parts.append("«сумка полна» ×%d" % s["bag_full"])
    for code, t, n in s.get("back") or []:
        parts.append("туда-обратно %s: взял со склада ×%d, убрал ×%d" % (code, t, n))
    if s.get("fails_h"):
        parts.append("неудач %s/ч" % _num(s["fails_h"]))
    c = s.get("bag")
    if c:
        parts.append("сумка %s, занято %d (%s), под сумки свободно %d из %d" % (capacity_text(c), c["used"], _pct(c["fill"] or 0),
                                                                               c["holders"], HOLDERS))
    there = "" if s["there_h"] >= window_h - 0.05 else " (в мире %s ч)" % _num(round(s["there_h"], 1))
    return "%s%s: %s." % (head, there, "; ".join(parts) or "дел не было")


def table(data, window_h=WINDOW_H, now=None):
    """Every bot's summary (bots.json order)."""
    out = []
    for e in entries(data):
        try:
            out.append(summary(data, e["id"], window_h, now))
        except Exception as ex:      # noqa: BLE001 — one bot's broken file does not hide the others
            out.append({"bot": e["id"], "name": e.get("name"), "error": "%s: %s" % (type(ex).__name__, ex)})
    return out


def main(argv):
    argv = list(argv)
    data = ctl.data_path()
    if "--data" in argv:
        i = argv.index("--data")
        data = argv[i + 1]
        del argv[i:i + 2]
    window = WINDOW_H
    if "--window" in argv:
        i = argv.index("--window")
        window = float(argv[i + 1])
        del argv[i:i + 2]
    as_json = "--json" in argv
    argv = [a for a in argv if a != "--json"]
    who = argv[0] if argv else "all"
    if who == "all":
        rows = table(data, window)
    else:
        e = next((b for b in entries(data) if str(b["id"]) == who or (b.get("name") or "").lower() == who.lower()), None)
        if e is None:
            print("нет такого бота: %s" % who)
            return 1
        rows = [summary(data, e["id"], window)]
    for s in rows:
        if as_json:
            print(json.dumps(s, ensure_ascii=False))
        elif s.get("error"):
            print("%s: %s" % (s.get("name"), s["error"]))
        else:
            fl = flags(s)
            print(line(data, s["bot"], window, s=s) + (" ‼ " + ", ".join(fl) if fl else ""))
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:      # noqa: BLE001
            pass
    sys.exit(main(sys.argv[1:]))
