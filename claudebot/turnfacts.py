"""Short facts in every soul turn, each said ONLY when it matters (14.11: «делай весь список, чтобы они знали
получше» — the agents are Haiku, every line is paid for each turn). All from files the turn already has, no world reads:

    failed(data, bid)      «не вышло» — the last 2–3 orders that failed in the last 15 minutes (own and the routine's), the
                           reason cut short; «not idle» and the server's restarts are no failure of the order
    gave(data, bid)        «отдал» — what it handed over in the last 30 minutes, to whom (e72: the same thing back and forth)
    received(data, bid)    «получил» — what was handed to it in the last 30 minutes, from whom (e122: both sides speak from the file)
    handed(data, bid)      «передачи» — both of these for 3 hours, with where a received thing went (e179); the turn says this one
    asked_give(data, bid)  «просят отдать» — a player's «отдай …» of the last 10 minutes with no give since (e132: «кому и куда?»)
    give_going(data, bid)  «передача идёт» — a give not ended yet: not to be sent twice (e132)
    where(data, bid, st)   «где я» — farther than 40 m from the village's centre: how far, how far the nearest store, and the
                           time to dark when it is close
    tools(st)              «инструменты на исходе» — a working tool under 20 % (or 3 uses) with no spare of its kind in the bag
    lacks(data, bid)       «к задуманному» — what the goal running now still lacks, as its own check counts it
    prices(data, bid)      «прайс: … | сделки: …» — its personal price list, the sales struck by it, who has paid, who owes
                           (17.11, pricelist.py)
    wants(data, bid, st)   «заявки» — a board request the bag can meet / an own one already in the bag, with its building and place
    potfood.lines          «гнилой котелок» / «еда впрок — в погреб» — potfood.py, each said once for what the bag holds (17.11)
    coal(data, bid, st)    «уголь (как знаешь)» — in the bag, in the stores it saw, its pits' latest word (coalfacts.py, e294)
    in_fire(data, bid)     «в костре твоё» — raw food it put on a fire to roast, the roast cut off (a new order) before it
                           ended: the food is not in the bag, and it is not lost (15.11 e112: Путята's 10 raw fish)
    lines(data, bid, st)   all of them, [] when nothing matters now
"""
import math
import re
import time

import items

FAIL_SPAN = 15 * 60         # seconds: failures of this age and less
FAIL_MAX = 3
GAVE_SPAN = 30 * 60
GAVE_MAX = 4
FAR = 40                    # metres from the village's centre: farther than this «где я» speaks
FAR_ALWAYS = 80             # metres: farther than this it is said every turn; between FAR and this only toward dark and in the dark
DUSK = 20.0                 # the game's hour the light fails, about (skilltree.NIGHT_AT)
DUSK_WITHIN = 2.0           # hours before it: said
DAWN = 5.0                  # the dark lasts until this hour
WORN = 0.2                  # share of a tool's durability: under this (or WORN_USES uses) it is running out
WORN_USES = 3
TOOL_RX = items.tool_rx(items.tools("firestarter", "spear", "bow", "fishingrod"), r"\b")
QUIET = re.compile(r"^(dropped:|interrupted:|not idle|replaced by|the bot is not in the world)")     # the server's, not the order's own failure
GAVE_RX = re.compile(r"gave (.+?) (\d+ [a-z][a-z0-9:-]*(?:, \d+ [a-z][a-z0-9:-]*)*)")      # «gave Ник 2 flint, 3 stone» (Items.cs)
THING_RX = re.compile(r"(\d+) ([a-z][a-z0-9:-]*)")


def _ru(code):
    import scene
    return scene.ru_name(code, "item")


def _ago(sec):
    return "только что" if sec < 90 else "%d мин назад" % (sec // 60)


def _events(data, bid):
    import scene
    return scene.tail_lines(scene.events_path(data, bid), 300000)


def _kind(e):
    """What an order is, for «the same order later went through»: its verb; a `seq` (the routine's errand) by its label."""
    do = str(e.get("do") or "")
    if do == "seq":
        return "seq:" + str(e.get("msg") or "").split(":")[0][:40]
    return do


def failed(data, bid, now=None, evs=None):
    now = time.time() if now is None else now
    evs = _events(data, bid) if evs is None else evs
    out, seen, mended = [], set(), set()
    for e in reversed(evs):
        t = float(e.get("t") or 0)
        if t and now - t > FAIL_SPAN:
            break
        if e.get("type") != "task":
            continue
        if e.get("state") in ("done", "ok"):
            mended.add(_kind(e))            # (a later one of this kind went through: the failure before it is old news)
            continue
        if e.get("state") != "failed" or e.get("reason") == "busy" or _kind(e) in mended:
            continue
        msg = str(e.get("msg") or "")
        if not msg or QUIET.search(msg):
            continue
        msg = re.sub(r"\s*\(in hand .*$", "", msg.split("; next:")[0]).strip()
        key = (e.get("do"), msg[:40])
        if key in seen:
            continue
        seen.add(key)
        try:                                # the mod's English as the resident reads it (modwords.py, 22.11)
            import modwords
            msg = modwords.translate(msg)
        except Exception:      # noqa: BLE001
            pass
        out.append("%s — %s" % (e.get("do"), msg[:100]))
        if len(out) >= FAIL_MAX:
            break
    return ("Не вышло за последние 15 мин: " + "; ".join(reversed(out))) if out else ""


def gave(data, bid, now=None, evs=None):
    now = time.time() if now is None else now
    evs = _events(data, bid) if evs is None else evs
    rows = {}
    for e in evs:
        t = float(e.get("t") or 0)
        if e.get("type") != "task" or e.get("state") != "done" or now - t > GAVE_SPAN or e.get("do") not in ("give", "seq"):
            continue
        for who, things in GAVE_RX.findall(str(e.get("msg") or "")):
            for n, code in THING_RX.findall(things):
                r = rows.setdefault((who, code.split(":")[-1]), [0, t])
                r[0] += int(n)
                r[1] = max(r[1], t)
    if not rows:
        return ""
    items = sorted(rows.items(), key=lambda kv: -kv[1][1])[:GAVE_MAX]
    return "Отдал за полчаса (уже у них): " + "; ".join("%s — %s ×%d (%s)" % (who, _ru(code), n, _ago(now - t))
                                           for (who, code), (n, t) in items)


GOT_RX = re.compile(r"\bgot (\d+) ([a-z][a-z0-9:_-]*) from ([^;]+?)(?:;|$)")      # «got 48 clayshingleblock-red from Василиса; bag: …»


def received(data, bid, now=None, evs=None):
    """«получил» — what was handed to it in the last 30 minutes, from whom: its turn has the result of a hand-over from the
    other side too (15.11 «Проба» e122: Ярополк «спасибо, сорок восемь черепиц взял», Василиса «отдать не вышло: черепицы у
    меня нет» — both from memory, the give had gone through)."""
    now = time.time() if now is None else now
    evs = _events(data, bid) if evs is None else evs
    rows = {}
    for e in evs:
        t = float(e.get("t") or 0)
        if e.get("type") != "bot" or now - t > GAVE_SPAN:
            continue
        m = GOT_RX.search(str(e.get("msg") or ""))
        if m:
            r = rows.setdefault((m.group(3).strip(), m.group(2).split(":")[-1]), [0, t])
            r[0] += int(m.group(1))
            r[1] = max(r[1], t)
    if not rows:
        return ""
    items = sorted(rows.items(), key=lambda kv: -kv[1][1])[:GAVE_MAX]
    return "Получил за полчаса (уже в сумке): " + "; ".join("%s — %s ×%d (%s)" % (who, _ru(code), n, _ago(now - t))
                                                           for (who, code), (n, t) in items)


def handed(data, bid, now=None, evs=None, st=None):
    """«передачи» — given and received in the last 3 hours, and where a received thing went after (handlog.py, 16.11
    «Проба» e179: Марфа and Лука about 12 cranberries she gave him two hours before; «уже в сумке» was said of what the
    body had put on the store). In the turn in place of gave() and received() — one line."""
    import handlog
    return handlog.line(data, bid, evs=_events(data, bid) if evs is None else evs, st=st, now=now)


def _centre(data, bid):
    import village
    return (village.view(village.load(data), bot=int(bid)) or {}).get("center")


def _near_store(data, bid, pos):
    import stocks
    a = stocks.area(data, stocks.area_key(data, bid))
    best = None
    for s in (a or {}).get("stores") or []:
        if s.get("kind") in stocks.NOT_STORES or not s.get("pos"):
            continue
        d = math.dist([pos[0], pos[-1]], [s["pos"][0], s["pos"][-1]])
        best = d if best is None or d < best else best
    return best


def where(data, bid, st, hour=None):
    b = (st or {}).get("bot") or {}
    pos = b.get("pos")
    if not pos:
        return ""
    if hour is None:
        m = re.search(r"(\d{1,2}):(\d{2})\s*$", str((st or {}).get("date") or ""))
        hour = int(m.group(1)) + int(m.group(2)) / 60.0 if m else None
    import feelflags
    dark = feelflags.DARK_WORDS              # (22.11: off while the dark does nothing to the body — no «уже темно»)
    toward = dark and hour is not None and DUSK - DUSK_WITHIN <= hour < DUSK
    night = dark and hour is not None and (hour >= DUSK or hour < DAWN)
    c = _centre(data, bid)
    if not c:
        return ""
    far = math.dist([pos[0], pos[-1]], [c[0], c[-1]])
    if far <= FAR or (far <= FAR_ALWAYS and not (toward or night)):
        return ""                   # (a miner or a scout who works far is told when the distance or the dark changes the sense)
    out = "Ты в %d м от центра деревни" % far
    try:
        s = _near_store(data, bid, pos)
        if s is not None:
            out += ", до ближнего склада %d м" % s
    except Exception:      # noqa: BLE001
        pass
    if night:
        out += "; уже темно"
    elif toward:
        out += "; темнеет через %s ч" % ("%.1f" % (DUSK - hour)).rstrip("0").rstrip(".")
    return out


def tools(st):
    b = (st or {}).get("bot") or {}
    rows = list(b.get("bag") or []) + list(((b.get("inv") or {}).get("hotbar") or {}).get("slots") or [])
    have = {}
    for i in rows:
        code = str(i.get("code") or "").split(":")[-1]
        if not TOOL_RX.match(code) or not i.get("durMax"):
            continue
        share = float(i.get("dur") or 0) / float(i["durMax"])
        have.setdefault(TOOL_RX.match(code).group(1), []).append((share, code, int(i.get("dur") or 0), int(i["durMax"])))
    out = []
    for kind, items in have.items():
        items.sort()
        share, code, dur, mx = items[0]
        if (share < WORN or dur <= WORN_USES) and not any(s >= WORN for s, _c, _d, _m in items):
            out.append("%s %d из %d" % (_ru(code), dur, mx))
    return ("Инструмент на исходе, запасного нет: " + ", ".join(out)) if out else ""


def lacks(data, bid):
    import occupation
    occ = occupation.load(data, bid)
    if not (occupation.running(occ) and occ.get("what") == "цель"):
        return ""
    w = (occ.get("detail") or {}).get("watch") or {}
    seen, need = w.get("seen") or {}, w.get("need") or {}
    miss = ["%s %d из %d" % (_ru(k) if re.fullmatch(r"[a-z][a-z0-9-]*", str(k)) else k, int(occupation._num(seen.get(k))),
                            int(occupation._num(n))) for k, n in need.items() if occupation._num(seen.get(k)) < occupation._num(n)]
    return ("К цели «%s» пока не хватает: %s" % (occupation.goal_words(occ), ", ".join(miss[:4]))) if miss else ""


FIRE_SPAN = 40 * 60         # seconds: a roast cut off this long ago and less
RAW_RX = re.compile(r"^(fish-raw|fishraw-|redmeat-raw|poultry-raw|bushmeat-raw|(?:cattail|tule|papyrus)root$|insect-)")
BAG_RX = re.compile(r"([a-z][a-z0-9:_-]*) x(\d+)")


def _bag_of(e):
    """{code: n} of the «bag: …» an event's text ends with, or None."""
    msg = str(e.get("msg") or "")
    if "bag: " not in msg:
        return None
    seg = msg.split("bag: ", 1)[1].split("; ")[0]
    out = {}
    for code, n in BAG_RX.findall(seg):
        out[code] = out.get(code, 0) + int(n)
    return out


def in_fire(data, bid, now=None, evs=None):
    """Raw food the bag gave to a fire: a roast order ended «stopped» or «failed» (replaced by another order, the server
    restarted) after the bag held raw food and before it did not. The roast puts it into the fire's slot and waits; its next
    order cuts the wait off, and the food stays in the fire (it roasts there, then stands in the output) — it is not lost, and
    another cook may take it over. 15.11 «Проба» e112: Путята's 10 raw fish «исчезли», he told the giver «не пойму, куда
    делись»; Забава finished them at the same fire."""
    now = time.time() if now is None else now
    evs = _events(data, bid) if evs is None else evs
    cut = None
    for e in evs:
        if e.get("type") == "task" and e.get("do") == "roast" and now - float(e.get("t") or 0) <= FIRE_SPAN:
            if e.get("state") in ("stopped", "failed"):
                cut = e
            elif e.get("state") in ("done", "ok"):
                cut = None                  # (a later roast ended well: what it put in, it took out)
    if cut is None:
        return ""
    t_cut = float(cut.get("t") or 0)
    before = after = now_bag = None
    for e in evs:
        bag = _bag_of(e)
        if bag is None:
            continue
        t = float(e.get("t") or 0)
        if t_cut - 600 <= t <= t_cut - 1 and any(RAW_RX.match(c) for c in bag):      # (the roast's own minutes)
            before = bag
        elif t > t_cut and after is None:
            after = bag
        now_bag = bag if t > t_cut else now_bag
    if not before or after is None:
        return ""
    missing = {c: n - max(after.get(c, 0), (now_bag or {}).get(c, 0)) for c, n in before.items() if RAW_RX.match(c)}
    missing = {c: n for c, n in missing.items() if n > 0}
    if not missing:
        return ""
    where = ""
    try:
        import workplaces
        pos = ((workplaces.memory(data, bid).get("roast") or {}).get("targets") or {}).get("firepit", {}).get("pos")
        if pos:
            where = " у костра в точке %d %d %d" % (pos[0], pos[1], pos[2])
    except Exception:      # noqa: BLE001
        pass
    return ("Не пропало, лежит в огне%s: %s — ты положил(а) это жарить, а приказ потом сменился, и сумка пуста от них. "
            "Забери: `fireout what=<что>` достаёт из костра в любой миг (свою долю — всегда); другой повар мог уже подобрать." % (
                where, ", ".join("%s ×%d" % (_ru(c), n) for c, n in sorted(missing.items(), key=lambda kv: -kv[1])[:3])))


ASK_SPAN = 10 * 60          # seconds: a player's «отдай» this young and less, not answered by a give since
ASK_RX = re.compile(r"\b(?:отда(?:й|йте|ть)|дай(?:те)?|верни(?:те)?|выдай(?:те)?)\b", re.I)    # (give, not carry: «принеси» is another order)
ASK_NOT = re.compile(r"\b(?:дай(?:те)?|отда(?:й|йте))\s+(?:мне\s+)?(?:знать|время|срок|подумать|совет|должное|слово)\b|\?\s*$", re.I)
GIVE_LIVE = ("accepted", "started", "progress")
GIVE_SPAN = 4 * 60


def _bot_names(data):
    import scene
    return {str(b.get("name") or "").casefold() for b in scene.entries(data) if b.get("name")}


def asked_give(data, bid, now=None, evs=None):
    """«просят отдать» — a player's «отдай (мне) …» (to this resident, or «все отдайте …») in the last 10 minutes that no give
    to them has followed. 15.11 «Проба» e132: «все отдайте клещи», «лука мне отдай» — Лука «кому и куда отдать?», Ярополк «кладу на
    склад» и обратно: the one who asks is the one to give to, and `give` takes a thing from the hand as well as the bag."""
    now = time.time() if now is None else now
    evs = _events(data, bid) if evs is None else evs
    bots = _bot_names(data)
    asks = {}
    for e in evs:
        t = float(e.get("t") or 0)
        if e.get("type") != "chat" or now - t > ASK_SPAN or not e.get("toBot"):
            continue
        who, text = str(e.get("from") or "").strip(), str(e.get("text") or "")
        if not who or who.casefold() in bots or not ASK_RX.search(text) or ASK_NOT.search(text):
            continue
        asks[who.casefold()] = (who, t, text)
    for e in evs:
        if e.get("type") != "task" or e.get("do") != "give":
            continue
        t = float(e.get("t") or 0)
        for key in list(asks):
            # (its give sent after the ask and still on its way, or ended naming the player, is the answer to it)
            if t >= asks[key][1] and (e.get("state") in GIVE_LIVE or key in str(e.get("msg") or "").casefold()):
                asks.pop(key, None)
    if not asks:
        return ""
    out = []
    for who, t, text in sorted(asks.values(), key=lambda a: -a[1])[:2]:
        out.append("%s (в %s): «%s»" % (who, time.strftime("%H:%M", time.localtime(t)), text[:80]))
    who0 = sorted(asks.values(), key=lambda a: -a[1])[0][0]
    return ("Просят отдать, отдано с тех пор ничего: %s. Кому — тому, кто просит: `give player=%s list=<вещь>[:сколько]` — вещь в руке или "
            "в сумке берётся одинаково; не спрашивай «кому и куда». Нет вещи — скажи прямо; нужна твоему делу — скажи, когда отдашь. "
            "«Кладу на склад» и «положил» — не отдача." % ("; ".join(out), who0))


def give_going(data, bid, now=None, evs=None):
    """«передача идёт» — a give sent and not ended yet (`--wait 60` ends without a result: «the order keeps running»). 15.11
    e132: Лука sent the same give of the tongs again, got «I have no tongs» — they were already in the player's hands."""
    now = time.time() if now is None else now
    evs = _events(data, bid) if evs is None else evs
    live = {}
    for e in evs:
        if e.get("type") != "task" or e.get("do") != "give" or not e.get("id"):
            continue
        t = float(e.get("t") or 0)
        if e.get("state") in GIVE_LIVE and now - t <= GIVE_SPAN:
            live[e["id"]] = t
        else:
            live.pop(e["id"], None)
    if not live:
        return ""
    return ("Твоя передача ещё идёт (итог придёт событием give done/failed): не отдавай то же второй раз — вторая скажет «I have no …», "
            "потому что первая уже забрала вещь.")


def wants(data, bid, st=None):
    """«заявки» — a request on the village's board the bag can meet, or an own one whose thing the bag already holds (15.11
    e142: Забава held the hay of her own request №158 for half a day, asking whom to give it to and where the build is)."""
    import wantsview
    return wantsview.turn_line(data, bid, st)


def prices(data, bid, now=None):
    """«прайс: …» — its personal price list, its open sales and debts, the hand-overs checked first (pricelist.py)."""
    import pricelist
    return pricelist.turn_line(data, bid, now)


def coal(data, bid, st=None, now=None):
    """«уголь» — the bag's, the stores' it saw, the pits' latest word, when coal matters now (coalfacts.py, e294)."""
    import coalfacts
    return coalfacts.turn_line(data, bid, st, now)


def lines(data, bid, st=None, now=None):
    """The facts that matter now, one short line each; a part that breaks is left out."""
    now = time.time() if now is None else now
    out = []
    try:
        evs = _events(data, bid)
    except Exception:      # noqa: BLE001
        evs = []
    for fn in (lambda: failed(data, bid, now, evs), lambda: handed(data, bid, now, evs, st), lambda: asked_give(data, bid, now, evs),
               lambda: give_going(data, bid, now, evs), lambda: wants(data, bid, st), lambda: where(data, bid, st),
               lambda: tools(st), lambda: lacks(data, bid), lambda: in_fire(data, bid, now, evs), lambda: prices(data, bid, now),
               lambda: coal(data, bid, st, now)):
        try:
            x = fn()
        except Exception:      # noqa: BLE001
            x = ""
        if x:
            out.append(x)
    try:
        import potfood
        out += potfood.lines(data, bid, st, now)
    except Exception:      # noqa: BLE001
        pass
    return out
