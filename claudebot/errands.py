"""Поручения игрока, которые ведёт код, у жителя без деревни (12.10: «создал нового непися-кузнеца внутри
своей базы и дал ему задание сковать кирки — тот не смог найти мастерскую и яму для обжига, а теперь просто бродит и ничего
не может сделать»).

Агент Михаила (Haiku) девять ходов только отвечал в чат («начну следующим ходом»), телу не дал ни одного приказа, и больше
его никто не будил. Теперь просьба игрока сделать вещи — поручение (ниточка `ковать`, handles_errands.py): агент решает,
что, сколько и для кого, а делает код, шаг за шагом, делами IdleRoutine (idlerest.py), как ремесло мастера в деревне.

Инструменты (kind tools): готовый, сделанный по поручению, ждёт в сумке; головка в сумке — у железа и стали, если просили,
закалка с огнеупорной глиной (на прочность) и отпуск, столько раз, сколько просили (риск раскола от 15 % — хватит), потом
на палку (`craft`); головки нет — со склада, где её видит перепись (база или своя деревня); нет и там — ковка на наковальне
из слитка (`smith`); металла нет — поручение стоит, агенту одна строка: чего не хватает. Готовое — тому, для кого (если он
в игре в 24 м), иначе в сундук, откуда брались головки. Мастерскую (наковальня и горн рядом) код находит сам (`find`) и
записывает в места бота: «кузня».

brain/errands.json пишет только распорядок (через LOCK: его дела кончаются в другом потоке); ниточка дописывает просьбы
в brain/errands-in.jsonl, распорядок забирает их при каждом взгляде.
"""
import json
import math
import os
import re
import threading
import time

import ctl
import jsonio

FILE, INBOX = "errands.json", "errands-in.jsonl"
LOCK = threading.Lock()

METALS = ("copper", "tinbronze", "bismuthbronze", "blackbronze", "iron", "meteoriciron", "steel")
FERROUS = ("iron", "meteoriciron", "steel")
PREFER = ("steel", "iron", "meteoriciron", "blackbronze", "bismuthbronze", "tinbronze", "copper")
METAL_RU = {"copper": "медь", "tinbronze": "оловянная бронза", "bismuthbronze": "висмутовая бронза",
            "blackbronze": "чёрная бронза", "iron": "железо", "meteoriciron": "метеоритное железо", "steel": "сталь"}
METAL_WORDS = [("мед", "copper"), ("олов", "tinbronze"), ("висмут", "bismuthbronze"), ("чёрн", "blackbronze"),
               ("черн", "blackbronze"), ("бронз", "tinbronze"), ("метеор", "meteoriciron"), ("желез", "iron"),
               ("стал", "steel")]

# word: tool code (+metal), head code (+metal), forged by the errand, Russian forms for 1, 2–4, 5+. (Axe heads are forged
# too since 18.10 e193: the mod's recipe= takes «axehead-iron» as a whole word, not a part of «pickaxehead-iron».)
TOOLS = {
    "кирка": ("pickaxe-", "pickaxehead-", True, ("кирка", "кирки", "кирок")),
    "мотыга": ("hoe-", "hoehead-", True, ("мотыга", "мотыги", "мотыг")),
    "лопата": ("shovel-", "shovelhead-", True, ("лопата", "лопаты", "лопат")),
    "молот": ("hammer-", "hammerhead-", True, ("молот", "молота", "молотов")),
    "топор": ("axe-felling-", "axehead-", True, ("топор", "топора", "топоров")),
    "пила": ("saw-", "sawblade-", True, ("пила", "пилы", "пил")),
    "коса": ("scythe-", "scythehead-", True, ("коса", "косы", "кос")),
    "нож": ("knife-generic-", "knifeblade-", True, ("нож", "ножа", "ножей")),
    # the prospecting pick (22.10: the base's prospector asks the smith for one, prospector.py)
    "щуп": ("prospectingpick-", "prospectingpickhead-", True, ("щуп", "щупа", "щупов")),
}
# («геологический молоток» before «молот»: it is the prospecting pick, not a hammer)
STEMS = [("щуп", "щуп"), ("геолог", "щуп"), ("prospect", "щуп"),
         ("кирк", "кирка"), ("pickaxe", "кирка"), ("мотыг", "мотыга"), ("hoe", "мотыга"), ("лопат", "лопата"),
         ("shovel", "лопата"), ("молот", "молот"), ("hammer", "молот"), ("топор", "топор"), ("axe", "топор"),
         ("пил", "пила"), ("saw", "пила"), ("кос", "коса"), ("scythe", "коса"), ("нож", "нож"), ("knife", "нож")]
MAX_RISK = 15               # Recommendation for autonomous "up to the limit", not an explicit cycle order.
# «Закалка до предела» (15.10: «столько раз, сколько я прошу, или сколько решит сам кузнец… много ресурсов — может
# изготовить шедевр»): quenched as long as the next quench's chance to shatter, after the temper, is below MAX_RISK.
UPTO = 20
MAX_N = 8
# Heads shattered in the water before the errand stops quenching and asks (18.10 e271: three iron shovel heads of five
# broke at 5–8 % — the game's own chance, 6 of 79 quenches since 12.10 — and the routine forged and quenched again and
# again, an ingot each; Михаил told the player «закаливать больше не буду» while it went on).
BREAK_ASK = 3
# A head comes off the anvil at ~1085 °C, above iron's quench range (1050): the game counts no quench until it has cooled
# below 200 °C once (state «overheat»), ~2.8 game hours at 120 °C·T/200 an hour — 6 min at 2 min a game hour, with a margin.
COOL_S = 420
HAMMER_MOLD = r"^toolmold-[a-z]+-fired-hammer$"
COPPER_FOR_HEAD = 20        # nuggets: 5 units each, a hammer head mold takes 100


def tool_word(w):
    w = str(w or "").lower()
    for stem, word in STEMS:
        if w.startswith(stem):
            return word
    return None


def metal_word(w):
    w = str(w or "").lower()
    if w in METALS:
        return w
    for stem, metal in METAL_WORDS:
        if w.startswith(stem):
            return metal
    return None


def plural(n, forms):
    n = abs(int(n))
    return forms[0] if n % 10 == 1 and n % 100 != 11 else forms[1] if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else forms[2]


def station(v):
    return isinstance(v, list) and len(v) == 3 and all(isinstance(x, (int, float)) for x in v)


def _p(pos):
    return " ".join(str(int(v)) for v in pos[:3])


# ---- the file ----

def _path(data, bot, name):
    return os.path.join(data, "claudebots", str(bot), "brain", name)


def _read(data, bot):
    d = ctl.read_json(_path(data, bot, FILE))
    if not isinstance(d, dict):
        d = {}
    d.setdefault("next", 1)
    d.setdefault("list", [])
    return d


def _take_inbox(data, bot, d):
    """The handle's requests (add, drop, again) into d; True if any."""
    path = _path(data, bot, INBOX)
    if not os.path.exists(path):
        return False
    taking = path + ".taking"
    try:
        os.replace(path, taking)
        with open(taking, encoding="utf-8") as f:
            lines = f.read().splitlines()
        os.remove(taking)
    except OSError:
        return False                    # the handle is writing it just now: next look
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        op = r.pop("op", None)
        if op == "add":
            r.update(id=d["next"], state="open", made=0, given=0, t=r.get("t") or round(time.time()))
            d["next"] += 1
            d["list"].append(r)
        elif op == "set":
            # The smith (or the player) decides again how many quenches: «закалка 2», «закалка до предела».
            e = next((x for x in d["list"] if x.get("id") == r.get("id")), None)
            if e is not None and "quench" in r:
                e["quench"] = int(r["quench"])
                if r.get('heatMode') in ('power', 'durability'):
                    e['heatMode'] = r['heatMode']
                if r.get("upto"):
                    e["upto"] = True
                else:
                    e.pop("upto", None)
                if e.get("finishing") is None and e.get("state") == "open":
                    e.pop("noquench", None)
                    e["brokenSeen"] = int(e.get("broken", 0))     # shattered ones before this word: not counted again
        elif op in ("drop", "again"):
            e = next((x for x in d["list"] if x.get("id") == r.get("id")), None)
            if e is None:
                continue
            if op == "drop":
                e["state"], e["closed"] = "dropped", round(time.time())
            else:
                for k in ("stuck", "aside", "finishing", "short", "told", "sticksAt", "stripAt", "branchy", "pickSticks"):
                    e.pop(k, None)
                if e.get("state") in ("done", "dropped") and e.get("made", 0) < e.get("n", 0):
                    e["state"] = "open"
    d["list"] = [e for e in d["list"] if e.get("state") == "open" or time.time() - e.get("closed", e.get("t", 0)) < 86400][-12:]
    return True


def load(data, bot):
    """The errands with the handle's requests taken in (and saved)."""
    d = _read(data, bot)
    if _take_inbox(data, bot, d):
        save(data, bot, d)
    return d


def save(data, bot, d):
    jsonio.write(_path(data, bot, FILE), d, indent=1)


def request(data, bot, rec):
    """From the handle: an add, drop or again for the routine to take in."""
    jsonio.append_line(_path(data, bot, INBOX), rec)


def update(data, bot, eid, fn):
    """fn(errand, all) on the errand eid, saved — from a deed's end, in whichever thread it comes."""
    with LOCK:
        d = load(data, bot)
        e = next((x for x in d["list"] if x.get("id") == eid), None)
        if e is not None:
            fn(e, d)
            save(data, bot, d)


def open_ones(data, bot):
    """The open errands as the agent's file shows them (requests not taken in yet too)."""
    d = _read(data, bot)
    out = [dict(e) for e in d["list"] if e.get("state") == "open"]
    dropped = set()
    try:
        with open(_path(data, bot, INBOX), encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if r.get("op") == "add":
                    out.append(dict(r, id="?", made=0, state="open"))
                elif r.get("op") == "drop":
                    dropped.add(r.get("id"))
                elif r.get("op") in ("set", "again"):
                    # As the routine will take it in (18.10 e276: Михаил set «закалка 1» while his routine was paused, and
                    # the list went on showing «закалка ×4» for 20 minutes — he asked the overseer why).
                    e = next((x for x in out if x.get("id") == r.get("id")), None)
                    if e is not None and r["op"] == "set" and "quench" in r:
                        e["quench"] = int(r["quench"])
                        e.pop("noquench", None)
                        if r.get("upto"):
                            e["upto"] = True
                        else:
                            e.pop("upto", None)
                        if r.get("heatMode") in ("power", "durability"):
                            e["heatMode"] = r["heatMode"]
                    elif e is not None:
                        e.pop("stuck", None)
    except (OSError, ValueError):
        pass
    # A drop not taken in yet is dropped already (18.10 e246: Михаил «ковать снять 9» twice — «снято», and «уже
    # поручено: №9» on the next order, the routine had not read the request in yet).
    return [e for e in out if e.get("id") not in dropped]


def what_of(e):
    """«4 кирки»."""
    t = TOOLS.get(e.get("word"))
    n = int(e.get("n", 1))
    return "%d %s" % (n, plural(n, t[3]) if t else e.get("word") or "?")


def describe(e):
    """One line: №1 кирки 2/4 для PlayerA (бронза), сейчас: …"""
    t = TOOLS.get(e.get("word"))
    forms = t[3] if t else (e.get("word") or "?",) * 3
    head = "№%s %s %d/%d" % (e.get("id"), forms[1] if e.get("n", 1) > 1 else forms[0], e.get("made", 0), e.get("n", 1))
    bits = []
    if e.get("for"):
        bits.append("для " + e["for"])
    if e.get("metal"):
        bits.append(METAL_RU.get(e["metal"], e["metal"]))
    if e.get("metals"):
        bits.append("сделаны: " + ", ".join("%s ×%d" % (METAL_RU.get(m, m), k) for m, k in e["metals"].items()))
    if e.get("quench"):
        # The order said every time (14.10 Михаил told the player «дальше насадка на палку» with the head not yet quenched).
        bits.append(("на эффективность: " if e.get('heatMode') == 'power' else "на прочность: ") + ("закалка до предела (пока риск раскола следующей закалки ниже %d%%)" % MAX_RISK if e.get("upto")
                     else "закалка ×%d" % e["quench"]) + (" (%s)" % e["noquench"] if e.get("noquench") else "")
                    + "; порядок: ковка головки → остыть ниже 200 °C (~7 мин; пока остывает — кую следующую) → закалка "
                      "с отпусками → насадка на палку (закалка головки переходит в молот)")
    cur = e.get("cur") or {}
    if e.get("inForge"):
        # (18.10 e276: a temper cut short by the server's restart left the head in the forge, and Михаил told the player
        # «четвёртой головки нет»)
        bits.append("в горне осталась %s — выну и продолжу" % e["inForge"])
    if e.get("quench") and cur.get("q"):
        # The head at the forge now, as the game counts it: the agent tells the player from this, not from memory.
        bits.append("головка в работе: закалок %d из %s, отпусков %d, риск раскола при следующей %d%% (после каждой закалки — "
                    "отпуск, он снижает риск; закаливать дальше — пока риск ниже %d%%)"
                    % (cur["q"], "предела" if e.get("upto") else int(e["quench"]), int(cur.get("t") or 0),
                       int(cur.get("risk") or 0), MAX_RISK))
    out = head + (" (" + ", ".join(bits) + ")" if bits else "")
    if e.get("state") != "open":
        out += " — " + {"done": "сделано", "dropped": "снято"}.get(e.get("state"), e.get("state") or "")
    elif e.get("stuck"):
        out += " — стоит: " + e["stuck"]
    elif e.get("now"):
        out += " — сейчас: " + e["now"]
    if e.get("short"):
        out += "; " + e["short"]
    return out


def line(data, bot):
    """For the agent's turn: what the code is doing for it now, or ""."""
    ones = open_ones(data, bot)
    if not ones:
        return ""
    return "Поручения (делает код, не ты руками; ковать — список): " + "; ".join(describe(e) for e in ones[:3])


# ---- the work ----

def next_deed(ctx, rt):
    """The next deed of the first open errand that has one, or None."""
    with LOCK:
        d = load(ctx.data, ctx.id)
        now = time.time()
        # The most pressing first (prio 1..5, 5 by default: 12.10 a scythe for Аве's hay before the rest of the pickaxes),
        # then in order.
        for e in sorted(d["list"], key=lambda x: int(x.get("prio") or 5)):
            if e.get("state") != "open" or e.get("aside", 0) > now:
                continue
            deed = tools_deed(ctx, rt, d, e) if e.get("kind") == "tools" else None
            if deed is not None:
                e["now"] = deed.label
                e.pop("stuck", None)
            save(ctx.data, ctx.id, d)
            if deed is not None:
                return deed
    return None


def pending(data, bot):
    """Whether some errand is open and not waiting for a thing nobody has (IdleRoutine rests only briefly then)."""
    return any(not e.get("stuck") for e in open_ones(data, bot))


def ready(data, bot):
    """Whether an open errand can take its next step now (not set aside, not cooling, not waiting for a thing)."""
    now = time.time()
    return any(not e.get("stuck") and float(e.get("aside") or 0) <= now and float(e.get("coolUntil") or 0) <= now
               for e in open_ones(data, bot))


def _rows(ctx, rx):
    """Census rows of stores in the bot's place (its village, else the base) whose code matches rx, nearest first."""
    import stocks
    import stocktake
    import homes
    area = ("village-%s" % ctx.vid) if ctx.v else "base"
    here = ctx.pos() or [0, 0, 0]
    r = re.compile(rx)
    rows = [h for h in stocks.holdings(ctx.data) if h.get("kind") == "store" and h.get("area") == area
            and r.search(h.get("code") or "") and int(h.get("n") or 0) > 0 and h.get("pos")
            and stocktake.available(ctx.rt, h) and not homes.foreign(ctx, h.get("pos"))]
    rows.sort(key=lambda h: math.dist([here[0], here[-1]], [h["pos"][0], h["pos"][-1]]))
    return rows


def _by_metal(rows, prefix, metals):
    """The row of the metal first in PREFER among `metals`."""
    order = [m for m in PREFER if m in metals]
    rows = [h for h in rows if h["code"][len(prefix):] in order]
    return min(rows, key=lambda h: order.index(h["code"][len(prefix):])) if rows else None


def _say(rt, text):
    rt.ask(None, "[поручение] " + text, important=True)


def _stuck(ctx, rt, e, why):
    """Nothing more can be done for now: the agent told once; looked at again in half an hour (things get brought)."""
    if e.get("stuck") != why:
        _say(rt, "№%d (%s) стоит: %s. Скажи %s, чего не хватает (по-своему, один раз); когда появится — python bot.py "
                 "ковать заново %d, не нужно — ковать снять %d." % (e["id"], what_of(e), why, e.get("for") or "игроку",
                                                                     e["id"], e["id"]))
    e["stuck"], e["aside"] = why, time.time() + 1800
    return None


def _take(key, label, code, n, pos, eid, data, bot, then=None, gone=None):
    """gone(e, d, msg): what to do when it is not there at all («took nothing», «no matching items»), instead of looking
    again in a minute; that answer is then the deed's plain end, not a failure (Deed.fine)."""
    import routine as r

    def got(rr, c, msg):
        if gone and re.search(NOTHING_THERE, msg or ""):
            return update(data, bot, eid, lambda e, d: gone(e, d, msg))
        if then:
            update(data, bot, eid, lambda e, d: then(e, d, msg))

    def missing(rr, c, msg):
        if gone and re.search(NOTHING_THERE, msg or ""):
            return update(data, bot, eid, lambda e, d: gone(e, d, msg))
        update(data, bot, eid, lambda e, d: e.__setitem__("aside", time.time() + 60))
    return r.Deed(key, "%s: %s ×%d" % (label, code, n),         # (not where: that it learns on opening — storeknow.py)
                  ["take", "what==" + code, "n=%d" % max(1, n), "pos=%d,%d,%d" % tuple(pos[:3])],
                  ok=r"took (?!nothing)", done=got, fail=missing, fine=NOTHING_THERE if gone else None)


# The mod's take finding none of it there (21.10 23:14–23:21 e436/e438: Михаил's «вынуть из горна» of a pickaxe head
# already in his bag was answered «no matching items in the container» three times, its mark stayed, the step was set
# aside half an hour and came back after it).
NOTHING_THERE = r"took nothing|no matching items in the container"


def tools_deed(ctx, rt, d, e):
    import routine as r
    data, bot, eid = ctx.data, ctx.id, e["id"]
    word = e.get("word")
    if word not in TOOLS:
        e["state"], e["closed"] = "dropped", round(time.time())
        return None
    tool, head, forgeable, forms = TOOLS[word]
    # With quenching asked and no metal named: iron or steel — the game hardens only those (18.10 14:38, e245: «4
    # железные лопаты с закалкой на 4 раза», the errand got no metal and the shovels were forged of the bronze at hand).
    metals = [e["metal"]] if e.get("metal") in METALS else list(FERROUS) if int(e.get("quench") or 0) else list(METALS)
    alt = "|".join(metals)
    tool_rx, head_rx = r"^%s(%s)$" % (re.escape(tool), alt), r"^%s(%s)$" % (re.escape(head), alt)
    outside(ctx, e, tool_rx)
    n, made, given = int(e.get("n", 1)), int(e.get("made", 0)), int(e.get("given", 0))

    # Made all (or no more can be made): what was made goes to whom it is for, then the errand is over.
    if made >= n or e.get("finishing"):
        carried = ctx.count(tool_rx)
        if given < made and carried:
            return _deliver(ctx, e, tool_rx, made - given)
        e["state"], e["closed"] = "done", round(time.time())
        where = e.get("put") or "отдал"
        metals = ", ".join("%s ×%d" % (METAL_RU.get(m, m), k) for m, k in (e.get("metals") or {}).items())
        notes = []
        if e.get("short"):
            notes.append(e["short"])
        if e.get("quench"):
            q = int(e.get("quenched", 0))
            notes.append(("закалено на эффективность: %d" if e.get('heatMode') == 'power' else "закалено на прочность: %d") % q if q else
                         "закалки нет: игра закаляет только железо и сталь, а эти — %s" % (metals or "из цветного металла"))
        _say(rt, "№%d готово: %d %s%s%s — %s.%s Скажи об этом %s по-своему; дело в todo закрой (todo done …)."
             % (eid, made, plural(made, forms), " из %d" % n if made < n else "", " (%s)" % metals if metals else "", where,
                "".join(" " + x + "." for x in notes), e.get("for") or "тому, кто просил"))
        return None

    # A head left in the forge (a quench or temper cut short: the server's restart, an order that replaced it) comes out
    # first, before another goes in, and goes on as one in the bag (18.10 e276: Михаил's temper of the fourth shovel head
    # broke off at the restart, the head lay in the forge, the next smith was refused «the forge holds another workpiece»).
    # The routine sees no end of a deed the restart or another order cut off (no hook is called then): `atForge`, set as
    # a quench or temper starts (Deed.started, idlerest.py) and taken off at its end, is still there — the head may lie
    # in the forge.
    forge = (d.get("workshop") or {}).get("forge")
    held = e.get("inForge") or e.get("atForge")
    rec = (getattr(rt, "st", None) or {}).get("workReceipt") or {}
    m = re.search(r"(?:quenched|tempered) %s: quenched (\d+)x, tempered (\d+)x.*?shatter on the next quench (\d+)%%"
                  % re.escape(str(held)), str(rec.get("msg") or "")) if held else None
    if m and rec.get("state") in ("done", "ok") and float(rec.get("t") or 0) >= float(e.get("atForgeAt") or 0):
        # The quench's (temper's) own receipt, later than the mark, says the head came out with it — the hook of that
        # deed was lost (a server restart: 22.10 10:50 and 11:54 e440, Михаил went «вынуть из горна» to an empty forge
        # and tempered a head tempered already): the mark off, its counts from the receipt.
        e.pop("inForge", None)
        e.pop("atForge", None)
        cur = e.get("cur") if (e.get("cur") or {}).get("code") == held else {"code": held}
        cur.update(q=int(m.group(1)), t=int(m.group(2)), risk=int(m.group(3)))
        e["cur"], held = cur, None
    if held and station(forge):
        def cleared(e2, d2, msg):
            e2.pop("inForge", None)
            e2.pop("atForge", None)

        def gone(e2, d2, msg):              # not in the forge: in the bag after all, or someone took it out
            e2.pop("inForge", None)
            e2.pop("atForge", None)
        # All of it: 14.10 an agent had stored 16 coal into the forge's workpiece slot.
        return _take("errand-forge-out", "вынуть из горна", held, 64, forge, eid, data, bot, then=cleared, gone=gone)

    # A head in the bag: quenched first (iron and steel, when asked), then put on a stick.
    code, have = ctx.best(head_rx)
    if code:
        metal = code[len(head):]
        cur = e.get("cur") if (e.get("cur") or {}).get("code") == code else None
        if cur is None:
            cur = e["cur"] = {"code": code, "q": 0, "t": 0, "risk": 5}
        want_q = int(e.get("quench") or 0)
        if metal in FERROUS and cur["t"] < cur["q"]:
            return _temper(ctx, e, code)        # a quenched head is tempered before anything else, quenching on or not
        lost = int(e.get("broken", 0)) - int(e.get("brokenSeen", 0))
        if metal in FERROUS and want_q and not e.get("noquench") and lost >= BREAK_ASK:
            e["noquench"] = "раскололось %d — дальше без закалки, пока не скажут «ковать закалка K %s»" % (lost, eid)
            _say(rt, "№%d (%s): при закалке раскололось %d головок — это шанс игры (у первой закалки 5 %%, у каждой следующей "
                     "больше), и каждая стоила слитка. Остальные делаю без закалки. Скажи %s по-своему; если всё же нужна "
                     "закалка дальше — python bot.py ковать закалка K %d." % (eid, what_of(e), lost, e.get("for") or "игроку", eid))
        if metal in FERROUS and want_q and not e.get("noquench"):
            if cur["q"] < want_q and (not e.get('upto') or cur["risk"] < MAX_RISK):
                now = time.time()
                # Heads still hot from the anvil (the newest `have` of them): the game counts no quench before they have
                # cooled below 200 °C (the mod's quench waits for that itself, standing).
                hot = [float(t) for t in (e.get("hot") or []) if now - float(t) < COOL_S][-have:]
                if cur["q"] == 0:
                    # While they cool, the next head is forged (14.10: «ты можешь ковать сразу несколько, пока
                    # прошлые остывают»): all the heads still wanted first, then the quenching of each in turn.
                    if forgeable and made + have < n:
                        d2 = _forge(ctx, rt, d, e, head, [metal], soft=True)
                        if d2 is not None and d2 is not False:
                            return d2
                    if hot and len(hot) >= have:
                        e["coolUntil"] = min(hot) + COOL_S
                        return None
                d2 = _quench_ready(ctx, rt, d, e)
                if d2 is not None:
                    return d2 or None
                return _quench(ctx, e, code)
        if not ctx.count(r"^stick$"):
            return _sticks(ctx, rt, e, 1)
        k = 1 if metal in FERROUS and want_q else max(1, min(have, n - made, ctx.count(r"^stick$")))

        def crafted(rr, c, msg, k=k, metal=metal):
            m = re.search(r"crafted (\d+)", msg or "")
            got = int(m.group(1)) if m else k

            def put(e2, d2):
                e2["made"] = int(e2.get("made", 0)) + got
                e2.setdefault("metals", {})[metal] = int((e2.get("metals") or {}).get(metal, 0)) + got
                if (e2.get("cur") or {}).get("q"):
                    e2["quenched"] = int(e2.get("quenched", 0)) + got
                e2.pop("cur", None)
            update(data, bot, eid, put)

        def failed(rr, c, msg):
            update(data, bot, eid, lambda e2, d2: e2.__setitem__("aside", time.time() + 120))
        return r.Deed("errand-craft", "насадить на палку: %s ×%d" % (tool + metal, k),
                      ["craft", "what=" + tool + metal, "n=%d" % k], ok=r"crafted [1-9]", done=crafted, fail=failed)

    # No head: from the stores the census sees.
    rows = _rows(ctx, head_rx)
    want_q = int(e.get("quench") or 0)
    row = _by_metal(rows, head, [m for m in metals if m in FERROUS] if want_q and any(
        h["code"][len(head):] in FERROUS for h in rows) else metals)
    if row:
        metal = row["code"][len(head):]
        k = 1 if metal in FERROUS and want_q else min(int(row["n"]), n - made)

        def from_chest(e2, d2, msg, pos=row["pos"]):
            e2.setdefault("src", list(pos[:3]))
        return _take("errand-head", "взять головки", row["code"], k, row["pos"], eid, data, bot, from_chest)

    # No heads anywhere: forged from an ingot.
    if forgeable:
        d2 = _forge(ctx, rt, d, e, head, metals)
        if d2 is not None:
            return d2 or None
    # Nothing more can be made.
    why = "ни головок (%s…), ни слитков на них тело в хранилищах не нашло%s" % (head, "" if forgeable else "; топорища куются только руками игрока")
    if made > 0:
        e["finishing"], e["short"] = True, "ещё %d не из чего: %s" % (n - made, why)
        return tools_deed(ctx, rt, d, e)
    return _stuck(ctx, rt, e, why)


def outside(ctx, e, tool_rx):
    """What of the errand's kind the smith made or handed its client by other orders while it was open — the agent's
    own craft, the overseer's — counts as the errand's (18.10 e284: the overseer had Михаил craft 3 shovels of the heads
    at hand and give them to the player, the errand knew nothing of them and made its 4 on top; the player: «сделал мне
    просто милион лопат, вместо 4»). The routine's own orders (its id prefix) are the errand's steps, counted by their hooks."""
    import routine as r
    entry = (getattr(ctx, "entries", None) or {}).get(ctx.id) or {}
    if not entry.get("events"):
        return
    path = os.path.join(ctx.data, *entry["events"].split("/"))
    start = e.get("evOff")
    if start is None:
        try:
            e["evOff"] = os.path.getsize(path)          # from now on: what came before the errand is not its
        except OSError:
            pass
        return
    events, e["evOff"] = ctl.read_events(path, int(start))
    rx = re.compile(tool_rx)
    who = str(e.get("for") or "")
    for ev in events:
        if ev.get("state") not in ("done", "ok") or str(ev.get("id") or "").startswith(r.PREFIX):
            continue
        msg = str(ev.get("msg") or "")
        if ev.get("do") == "craft":
            m = re.match(r"crafted (\d+) ([a-z0-9-]+)", msg)
            if m and rx.search(m.group(2)) and int(e.get("made", 0)) < int(e.get("n", 1)):
                k = min(int(m.group(1)), int(e.get("n", 1)) - int(e.get("made", 0)))
                e["made"] = int(e.get("made", 0)) + k
                metal = m.group(2).rsplit("-", 1)[-1]
                e.setdefault("metals", {})[metal] = int((e.get("metals") or {}).get(metal, 0)) + k
                e["outside"] = int(e.get("outside", 0)) + k
        elif ev.get("do") == "give" and who:
            m = re.match(r"gave (\S+) (\d+) ([a-z0-9-]+)", msg)
            if m and m.group(1).lower() == who.lower() and rx.search(m.group(3)):
                e["given"] = min(int(e.get("made", 0)), int(e.get("given", 0)) + int(m.group(2)))


def _deliver(ctx, e, tool_rx, left):
    """The made ones of one code (the most of; tin bronze and copper ones are separate stacks) to whom they are for."""
    import routine as r
    data, bot, eid = ctx.data, ctx.id, e["id"]
    code, have = ctx.best(tool_rx)
    k = max(1, min(have, left))
    who = e.get("for")
    near = next((p for p in ctx.state().get("players") or [] if who and p.get("name") == who and float(p.get("dist") or 999) <= 24), None)
    if who and not near:
        # A resident it is for (12.10 a scythe for Аве): given into its bag wherever it is at the base (give walks to it).
        try:
            mates = {str(b.get("name") or "").lower() for b in ctl.bots_list()}
        except Exception:       # noqa: BLE001
            mates = set()
        if who.lower() in mates:
            near = {"name": who}

    def given(rr, c, msg, how):
        m = re.search(r"put (\d+) items", msg or "")
        n = min(k, int(m.group(1))) if m else k

        def put(e2, d2):
            e2["given"] = int(e2.get("given", 0)) + n
            _put(e2, how, n)
        update(data, bot, eid, put)

    def not_given(rr, c, msg):
        def put(e2, d2):
            e2["aside"] = time.time() + 60
            if not re.search(r"container is full|no store with room|no path|could not get", msg or ""):
                return
            if station(e2.get("src")):
                e2["src"] = None            # that chest is full or out of reach (12.10): any store with room near it
                return
            # No store near has room: the rest stays in the bag, said so (not tried forever).
            left = int(e2.get("made", 0)) - int(e2.get("given", 0))
            e2["given"] = int(e2.get("made", 0))
            _put(e2, "у меня в сумке (в сундуках рядом нет места)", left)
        update(data, bot, eid, put)
    if near:
        return r.Deed("errand-give", "отдать %s: %s ×%d" % (who, code, k), ["give", "player=" + who, "list==%s:%d" % (code, k)],
                      ok=r"gave ", done=lambda rr, c, msg: given(rr, c, msg, "отдал %s в руки" % who), fail=not_given)
    # On a rack by the forge when one has a free hook (13.10: «повесить все кирки, что ты ковал, в мастерской
    # на стены» — they lay in the chests), else into the chest as before.
    forge = (load(data, bot).get("workshop") or {}).get("forge")
    rack = _rack_near(ctx, forge) if station(forge) and time.time() - float(e.get("norack") or 0) > 1800 else None
    if rack:
        def hung(rr, c, msg):
            m = re.search(r"hung on the racks: ([^;]*)", msg or "")
            got = [x for x in (m.group(1).split(", ") if m else []) if x.strip() == code]

            def put(e2, d2):
                e2["given"] = int(e2.get("given", 0)) + len(got)
                _put(e2, "на стойке у горна %s" % _p(rack), len(got))
            update(data, bot, eid, put)

        def no_hook(rr, c, msg):
            def put(e2, d2):
                e2["norack"] = time.time()          # the rack full or out of reach: the chest for half an hour
            update(data, bot, eid, put)
        return r.Deed("errand-hang", "повесить готовое на стойку у горна: %s ×%d" % (code, k),
                      ["hang", "what==" + code, "pos=%d,%d,%d" % tuple(rack), "r=6"], ok=r"hung on the racks",
                      done=hung, fail=no_hook)
    src = e.get("src")
    argv = ["store", "what==" + code, "n=%d" % k] + (["pos=%d,%d,%d" % tuple(src)] if station(src) else [])
    return r.Deed("errand-store", "убрать готовое: %s ×%d" % (code, k), argv, ok=r"put [1-9]",
                  done=lambda rr, c, msg: given(rr, c, msg, "в сундуке " + (_p(src) if station(src) else
                                                                            (re.search(r"container at ([-\d ]+)", msg or "") or [None, "у мастерской"])[1])),
                  fail=not_given)


def _rack_near(ctx, forge, r=10):
    """A wall rack with a free hook within r of the forge, by the census (kind «rack»), the nearest; None."""
    try:
        import stocks
        area = stocks.area(ctx.data, stocks.area_key(ctx.data, ctx.id)) or {}
    except Exception:       # noqa: BLE001
        return None
    racks = [list(s["pos"][:3]) for s in area.get("stores") or [] if s.get("kind") == "rack" and s.get("pos")
             and int(s.get("free") or 0) > 0 and math.dist(s["pos"][:3], forge[:3]) <= r]
    return min(racks, key=lambda p: math.dist(p, forge[:3])) if racks else None


def _put(e, how, n):
    """Where the made ones went, each place with its count (12.10 the report said «отдал в руки» of all three, while two
    lay in the workshop's chest and one was given)."""
    parts = e.setdefault("puts", {})
    parts[how] = int(parts.get(how, 0)) + int(n)
    e["put"] = "; ".join("%d %s" % (v, h) for h, v in parts.items())


def _sticks(ctx, rt, e, n):
    """Sticks for the hafts: from the stores, else off the branchy leaves of the trees near — a stick each (ordinary
    leaves give one in fifty, with shears or by hand alike: 12.10 Михаил stripped 14 low ordinary leaves of two
    trees, «sticks +0»). `dig` breaks just those blocks as the game does, the drops are picked up after."""
    import routine as r
    data, bot, eid = ctx.data, ctx.id, e["id"]
    rows = _rows(ctx, r"^stick$")
    if rows:
        return _take("errand-stick", "взять палки", "stick", max(n, 4), rows[0]["pos"], eid, data, bot)
    if e.get("pickSticks"):
        def picked(rr, c, msg):
            update(data, bot, eid, lambda e2, d2: e2.pop("pickSticks", None))
        return r.Deed("errand-pick-sticks", "подобрать палки", ["pickup", "what=stick", "r=10"], done=picked, fail=picked)
    cells = e.get("branchy")
    if cells:
        first = cells[0]
        group = [c for c in cells if math.dist(c, first) <= 4][:max(2, n + 2)]

        def drop(cs, picked):
            def put(e2, d2):
                left = [c for c in e2.get("branchy") or [] if c not in cs]
                if left:
                    e2["branchy"] = left
                else:
                    e2.pop("branchy", None)
                    if not picked:
                        e2["sticksAt"] = time.time()
                if picked:
                    e2["pickSticks"] = True
                    e2.pop("sticksAt", None)        # found some: the next ones are looked for at once
            return put
        me = ctx.pos()
        if not me or math.dist([me[0], me[1], me[2]], [first[0] + 0.5, first[1] + 1, first[2] + 0.5]) > 4:
            # To the tree first, by its ground (12.10 the dig's own walk from the workshop found no way round the base's
            # wall, a plain goto went through the gate; a leaf buried under the base's floor has no way at all).
            return r.Deed("errand-to-tree", "дойти до дерева с ветвистой листвой (%d %d %d)" % tuple(first),
                          ["goto", "x=%.1f" % (first[0] + 0.5), "y=%d" % (first[1] + 1), "z=%.1f" % (first[2] + 0.5), "near=2.5"],
                          ok=r"arrived|already", fail=lambda rr, c, msg: update(data, bot, eid, drop([first], False)))
        return r.Deed("errand-sticks", "наломать палок с ветвистой листвы (%d)" % len(group),
                      ["dig", "cells=" + json.dumps(group, separators=(",", ":")), "only=leavesbranchy"],
                      ok=r"dug [1-9]|stick", done=lambda rr, c, msg: update(data, bot, eid, drop(group, True)),
                      fail=lambda rr, c, msg: update(data, bot, eid, drop(group, False)))
    if time.time() - float(e.get("sticksAt") or 0) < 1800:
        return _stuck(ctx, rt, e, "нет палок: в хранилищах тело их не нашло, а ветвистой листвы рядом не достать")
    here = ctx.pos() or [0, 0, 0]

    def found(rr, c, msg):
        hits = []
        for m in re.finditer(r"(?m)^\s*(-?\d+) (-?\d+) (-?\d+) (?:game:)?leavesbranchy-", msg or ""):
            p = [int(m.group(1)), int(m.group(2)), int(m.group(3))]
            if here[1] - 3 <= p[1] <= here[1] + 4:      # within reach from the ground near, not a high crown
                hits.append(p)

        def put(e2, d2):
            if hits:
                e2["branchy"] = hits[:8]
            else:
                e2["sticksAt"] = time.time()
        update(data, bot, eid, put)

    def missed(rr, c, msg):
        update(data, bot, eid, lambda e2, d2: e2.__setitem__("sticksAt", time.time()))
    return r.Deed("errand-find-sticks", "найти ветвистую листву на палки", ["find", "what=leavesbranchy", "r=32"],
                  done=found, fail=missed)


def _quench_ready(ctx, rt, d, e):
    """Fire clay for the coat and the forge known; a deed for what is missing, False — wait, None — ready."""
    import routine as r
    ws = _workshop(ctx, rt, d, e)
    if not isinstance(ws, tuple):
        return ws if ws is not None else _stuck(ctx, rt, e, "не нашёл мастерскую (наковальню и горн рядом) в 48 м") or False
    if e.get('heatMode') != 'power' and not ctx.count(r"^clay-fire$"):
        rows = _rows(ctx, r"^clay-fire$")
        if rows:
            return _take("errand-clay", "взять огнеупорную глину", "clay-fire", 4, rows[0]["pos"], e["id"], ctx.data, ctx.id)
        return _stuck(ctx, rt, e, "нет огнеупорной глины на закалку") or False
    return _fuel(ctx, e, ws[1])


# What the forge burns: above 1000 °C, as the mod's IsForgeFuel (14.10: Михаил stood «нет угля для горна» with anthracite
# in the bag and 16 bituminous coal in the forge — only charcoal counted).
FORGE_FUELS = ("charcoal", "coke", "ore-lignite", "ore-bituminouscoal", "ore-anthracite")
FORGE_FUEL = r"^(%s)$" % "|".join(FORGE_FUELS)


def _fuel_have(ctx, forge=None):
    """The most of one forge fuel in the bag (the forge takes one kind at a time) and what burns in the forge itself."""
    have = max(ctx.count(r"^%s$" % re.escape(c)) for c in FORGE_FUELS)
    if station(forge):
        import stocks
        for a in stocks.census(ctx.data).get("areas") or []:
            for o in a.get("objects") or []:
                if list(o.get("pos") or []) == list(forge):
                    have += sum(int(i.get("n") or 0) for i in o.get("contents") or []
                                if i.get("slot") == 1 and re.search(FORGE_FUEL, (i.get("code") or "").split(":")[-1]))
    return have


def _fuel(ctx, e, forge=None):
    """Fuel for the forge (4 in the bag and the forge), or None when there is."""
    if _fuel_have(ctx, forge) >= 4:
        return None
    now = time.time()
    gone = [g for g in e.get("fuelGone") or [] if now - g[2] < FUEL_GONE_KEEP]
    # A stack just taken whole (or found empty) still stands in the census until its next look at that store: not again
    # (22.10 14:29 Михаил: ore-bituminouscoal x1 taken, 3 s later the same trunk «no matching items», then lignite x2 the
    # same way; the anthracite ×8 in the trunk above it only at the third try).
    rows = [h for h in _rows(ctx, FORGE_FUEL)
            if not any(list(g[0]) == list(h["pos"][:3]) and g[1] == h["code"] and (h.get("t") or 0) <= g[2] for g in gone)]
    if not rows:
        return None
    # One kind burns at a time: the nearest stack that has a whole load, else the biggest one.
    row = next((h for h in rows if int(h["n"]) >= FUEL_LOAD), None) or max(rows, key=lambda h: int(h["n"]))
    pos, code, n = list(row["pos"][:3]), row["code"], min(FUEL_LOAD, int(row["n"]))

    def emptied(x, d, msg):
        m = re.search(r"took \S+ x(\d+)", msg or "")
        if not m or int(m.group(1)) >= int(row["n"]):
            x["fuelGone"] = [g for g in x.get("fuelGone") or [] if time.time() - g[2] < FUEL_GONE_KEEP][-7:] + [[pos, code, time.time()]]
    return _take("errand-charcoal", "взять угля для горна", code, n, pos, e["id"], ctx.data, ctx.id, then=emptied, gone=emptied)


FUEL_LOAD = 8
FUEL_GONE_KEEP = 600    # s: a census look of that store after it counts again


def _quench(ctx, e, code):
    import routine as r
    data, bot, eid = ctx.data, ctx.id, e["id"]
    forge = (_read(data, bot).get("workshop") or {}).get("forge")

    def counted(rr, c, msg):
        if "shattered" in (msg or ""):
            return failed(rr, c, msg)       # the game's chance, not the deed's fault (fine below)

        def put(e2, d2):
            e2.pop("atForge", None)
            m = re.search(r"quenched (\d+)x, tempered (\d+)x.*?shatter on the next quench (\d+)%", msg or "")
            cur = e2.get("cur") or {"code": code}
            if m:
                cur.update(q=int(m.group(1)), t=int(m.group(2)), risk=int(m.group(3)))
            else:
                cur["q"] = int(cur.get("q", 0)) + 1
            e2["cur"] = cur
        update(data, bot, eid, put)

    def failed(rr, c, msg):
        def put(e2, d2):
            e2.pop("atForge", None)
            if "shattered" in (msg or ""):
                e2.pop("cur", None)
                e2["broken"] = int(e2.get("broken", 0)) + 1
                e2["short"] = "раскололось при закалке: %d" % e2["broken"]
            elif re.search(r"no water|gain nothing|knows no quenching", msg or ""):
                e2["noquench"] = "нет воды у горна" if "no water" in msg else "не закаляется"
            else:
                e2["aside"] = time.time() + 120
        update(data, bot, eid, put)
    power = e.get('heatMode') == 'power'
    argv = ["quench", "what==" + code, "clay=false" if power else "clay=true"] + (["mode=power"] if power else []) + (["forge=%d,%d,%d" % tuple(forge)] if station(forge) else [])
    # A head shattered in the water is the game's chance, handled here (a new one is forged): not a failure that sets the
    # routine's quench aside for half an hour after the third (15.10 two heads of four broke at 8 and 12 %).
    deed = r.Deed("errand-quench", ("закалить на эффективность: %s" if power else "закалить на прочность: %s") % code, argv,
                  ok=r"quenched [^:]*: quenched [1-9]", done=counted, fail=failed, fine=r"shattered in the water")
    deed.started = _at_forge(data, bot, eid, code)
    return deed


def _temper(ctx, e, code):
    import routine as r
    data, bot, eid = ctx.data, ctx.id, e["id"]
    forge = (_read(data, bot).get("workshop") or {}).get("forge")

    def counted(rr, c, msg):
        def put(e2, d2):
            e2.pop("atForge", None)
            m = re.search(r"quenched (\d+)x, tempered (\d+)x.*?shatter on the next quench (\d+)%", msg or "")
            cur = e2.get("cur") or {"code": code, "q": 1}
            if m:
                cur.update(q=int(m.group(1)), t=int(m.group(2)), risk=int(m.group(3)))
            else:
                cur["t"] = cur.get("q", 1)
            e2["cur"] = cur
        update(data, bot, eid, put)

    def failed(rr, c, msg):
        def put(e2, d2):
            e2.pop("atForge", None)
            if "nothing to temper" in (msg or ""):
                cur = e2.get("cur") or {"code": code}
                cur["t"] = cur.get("q", 0)
                e2["cur"] = cur
            else:
                e2["aside"] = time.time() + 120
        update(data, bot, eid, put)
    argv = ["quench", "what==" + code, "temper=true"] + (["forge=%d,%d,%d" % tuple(forge)] if station(forge) else [])
    deed = r.Deed("errand-temper", "отпустить после закалки: %s" % code, argv, ok=r"tempered ", done=counted, fail=failed)
    deed.started = _at_forge(data, bot, eid, code)
    return deed


def _at_forge(data, bot, eid, code):
    """For Deed.started: the head goes to the forge now (its end takes the mark off; a restart leaves it — e276)."""
    return lambda: update(data, bot, eid, lambda e2, d2: e2.update(atForge=code, atForgeAt=time.time()))


def _workshop(ctx, rt, d, e):
    """(anvil, forge) of the workshop, or a deed looking for them, or None when none was found lately."""
    import routine as r
    import places
    ws = d.setdefault("workshop", {})
    for k in ("anvil", "forge"):
        # Moved or broken since (14.10: the player moved the anvil from the mill into the workshop, and Михаил kept
        # forging at the old place): the census no longer sees it there — look for the workshop again.
        if station(ws.get(k)) and places.standing(ctx.data, ws[k], k) is False:
            rt.note("мастерская: %s у %s больше нет — ищу заново" % ("наковальни" if k == "anvil" else "горна", _p(ws[k])))
            with LOCK:
                d2 = load(ctx.data, ctx.id)
                w = d2.setdefault("workshop", {})
                w["anvil"] = w["forge"] = None
                w["missed"] = 0
                save(ctx.data, ctx.id, d2)
            ws["anvil"] = ws["forge"] = None
            ws["missed"] = 0
            break
    if station(ws.get("anvil")) and station(ws.get("forge")):
        return tuple(ws["anvil"]), tuple(ws["forge"])
    if time.time() - float(ws.get("missed") or 0) < 1800:
        return None
    data, bot = ctx.data, ctx.id

    def missed(rr, c, msg):
        with LOCK:
            d2 = load(data, bot)
            d2.setdefault("workshop", {})["missed"] = time.time()
            save(data, bot, d2)
    if station(ws.get("anvil")):
        a = ws["anvil"]

        def forge_found(rr, c, msg):
            m = re.search(r"(?m)^\s*(-?\d+) (-?\d+) (-?\d+) (?:game:)?forge\b", msg or "")
            with LOCK:
                d2 = load(data, bot)
                w = d2.setdefault("workshop", {})
                if m:
                    w["forge"] = [int(m.group(1)), int(m.group(2)), int(m.group(3))]
                    places.put(data, bot, "кузня", w["forge"], "горн; наковальня %s" % _p(w["anvil"]))
                else:
                    w["anvil"], w["missed"] = None, time.time()
                save(data, bot, d2)
        return r.Deed("errand-find-forge", "найти горн у наковальни",
                      ["find", "what=forge", "r=6", "x=%d" % a[0], "z=%d" % a[2]], done=forge_found, fail=missed)

    def anvil_found(rr, c, msg):
        m = re.search(r"(?m)^\s*(-?\d+) (-?\d+) (-?\d+) (?:game:)?anvil-[a-z]+\b", msg or "")
        with LOCK:
            d2 = load(data, bot)
            w = d2.setdefault("workshop", {})
            if m:
                w["anvil"] = [int(m.group(1)), int(m.group(2)), int(m.group(3))]
            else:
                w["missed"] = time.time()
            save(data, bot, d2)
    return r.Deed("errand-find-anvil", "найти мастерскую: наковальню", ["find", "what=anvil", "r=48"],
                  done=anvil_found, fail=missed)


def _placed(ctx, rx):
    """Blocks standing in the bot's place by the census objects (a mold on the floor…) whose code matches rx, nearest first."""
    import stocks
    key = ("village-%s" % ctx.vid) if ctx.v else "base"
    here = list((ctx.pos() or [0, 0, 0])[:3])
    r = re.compile(rx)
    out = [list(o["pos"][:3]) for a in stocks.census(ctx.data).get("areas") or [] if a.get("key") == key
           for o in a.get("objects") or [] if o.get("pos") and r.search((o.get("block") or "").split(":")[-1])]
    out.sort(key=lambda p: math.dist(here, p))
    return out


def _cast_hammer(ctx, rt, e):
    """No hammer and no hammer head in the bag or the stores (14.10 e110: the hammer broke, Михаил stood «жду молот или
    починку», and the player led him by the hand: the mold, copper, the crucible): a copper head cast in a hammer mold
    standing in the place (`smelt`, nuggets from the stores); the caller puts it on a stick. None — no mold standing, no
    crucible or not copper enough."""
    import routine as r
    data, bot, eid = ctx.data, ctx.id, e["id"]
    molds = _placed(ctx, HAMMER_MOLD)
    if not molds:
        return None
    mold = molds[0]
    if e.get("castAt") == mold:
        # Poured, still cooling in the mold when the smelt gave up waiting: taken out once hard.
        def took(rr, c, msg):
            update(data, bot, eid, lambda e2, d2: e2.pop("castAt", None))

        def notyet(rr, c, msg):
            def put(e2, d2):
                if re.search(r"no cast", msg or ""):
                    e2.pop("castAt", None)
                else:
                    e2["aside"] = time.time() + 60
            update(data, bot, eid, put)
        return r.Deed("errand-casts", "вынуть медную головку молота из формы (%s)" % _p(mold),
                      ["casts", "molds=[[%d,%d,%d]]" % tuple(mold), "wait=120"], ok=r"took [1-9]", done=took, fail=notyet)
    if not ctx.count(r"^crucible-"):
        rows = _rows(ctx, r"^crucible-[a-z]+-fired$")
        if not rows:
            return None
        return _take("errand-crucible", "взять тигель", rows[0]["code"], 1, rows[0]["pos"], eid, data, bot)
    have = ctx.count(r"^nugget-nativecopper$")
    if have < COPPER_FOR_HEAD:
        rows = _rows(ctx, r"^nugget-nativecopper$")
        if not rows or have + sum(int(h["n"]) for h in rows) < COPPER_FOR_HEAD:
            return None
        return _take("errand-copper", "взять самородки меди на головку молота", "nugget-nativecopper",
                     COPPER_FOR_HEAD - have, rows[0]["pos"], eid, data, bot)

    def poured(rr, c, msg):
        update(data, bot, eid, lambda e2, d2: e2.pop("castFail", None))

    def failed(rr, c, msg):
        def put(e2, d2):
            if re.search(r"no empty mold|still cooling|took 0", msg or ""):
                e2["castAt"] = mold
            else:
                e2["aside"] = time.time() + 300
                e2["castFail"] = (msg or "")[:160]
        update(data, bot, eid, put)
    return r.Deed("errand-cast-hammer", "отлить себе медную головку молота в форме (%s)" % _p(mold),
                  ["smelt", "metal=copper", "molds=[[%d,%d,%d]]" % tuple(mold), "take=true"],
                  ok=r"took [1-9]", done=poured, fail=failed)


def _forge(ctx, rt, d, e, head, metals, soft=False):
    """A deed towards forging one head from an ingot (the ingot, the workshop, a hammer, tongs, charcoal, then `smith`),
    None — no metal for it anywhere, False — waits (looked at again later). soft: the next head forged ahead while those in
    the bag cool — whatever is missing for it is no stop (None), the heads at hand go on to their quenching."""
    import routine as r
    data, bot, eid = ctx.data, ctx.id, e["id"]
    if soft and float(e.get("forgeAside") or 0) > time.time():
        return None

    def stuck(why):
        return None if soft else (_stuck(ctx, rt, e, why) or False)
    want_q = int(e.get("quench") or 0)
    pool = [m for m in metals if m in FERROUS] if want_q else list(metals)
    # The metal to quench first — in the bag, then in the stores — and another only after (18.10 e245: the bag's most
    # plentiful ingot was taken, tin bronze, for shovels to quench four times).
    ingot, _ = ctx.best(r"^ingot-(%s)$" % "|".join(pool or metals))
    if not ingot:
        rows = _rows(ctx, r"^ingot-(%s)$" % "|".join(metals))
        row = _by_metal(rows, "ingot-", pool)
        if row:
            return _take("errand-ingot", "взять слиток", row["code"], 1, row["pos"], eid, data, bot)
        ingot, _ = ctx.best(r"^ingot-(%s)$" % "|".join(metals))
    if not ingot:
        row = _by_metal(rows, "ingot-", metals)
        if not row:
            return None
        return _take("errand-ingot", "взять слиток", row["code"], 1, row["pos"], eid, data, bot)
    ws = _workshop(ctx, rt, d, e)
    if not isinstance(ws, tuple):
        return ws if ws is not None else stuck("не нашёл мастерскую (наковальню и горн рядом) в 48 м")
    anvil, forge = ws
    if not ctx.has("hammer"):
        rows = _rows(ctx, r"^hammer-(%s)$" % "|".join(METALS))
        if rows:
            return _take("errand-hammer", "взять молот", rows[0]["code"], 1, rows[0]["pos"], eid, data, bot)
        hh, _ = ctx.best(r"^hammerhead-(%s)$" % "|".join(METALS))
        if hh:
            if not ctx.count(r"^stick$"):
                return _sticks(ctx, rt, e, 1)
            return r.Deed("errand-hammer-make", "насадить молот себе", ["craft", "what=hammer-" + hh[len("hammerhead-"):], "n=1"],
                          ok=r"crafted [1-9]", fail=lambda rr, c, msg: update(data, bot, eid, lambda e2, d2: e2.__setitem__("aside", time.time() + 120)))
        rows = _rows(ctx, r"^hammerhead-(%s)$" % "|".join(METALS))
        if rows:
            return _take("errand-hammerhead", "взять головку молота себе", rows[0]["code"], 1, rows[0]["pos"], eid, data, bot)
        cast = _cast_hammer(ctx, rt, e)
        if cast is not None:
            return cast
        return stuck("нет молота для ковки: ни молота, ни его головки тело в хранилищах не нашло, ни формы молота (toolmold-…-hammer), поставленной на пол, с тиглем и 20 самородками меди — тогда отолью головку сам")
    if not ctx.count(r"^tongs"):
        rows = _rows(ctx, r"^tongs")
        if rows:
            return _take("errand-tongs", "взять клещи", rows[0]["code"], 1, rows[0]["pos"], eid, data, bot)
        if ctx.count(r"^stick$") < 6:
            return _sticks(ctx, rt, e, 6)
        if not ctx.count(r"^rope$"):
            rows = _rows(ctx, r"^rope$")
            if not rows:
                return stuck("нет клещей и верёвки на них")
            return _take("errand-rope", "взять верёвку на клещи", "rope", 1, rows[0]["pos"], eid, data, bot)
        return r.Deed("errand-tongs-make", "сделать клещи", ["craft", "what=tongs", "n=1"], ok=r"crafted [1-9]",
                      fail=lambda rr, c, msg: update(data, bot, eid, lambda e2, d2: e2.__setitem__("aside", time.time() + 120)))
    fuel = _fuel(ctx, e, forge)
    if fuel is not None:
        return fuel
    if _fuel_have(ctx, forge) < 4:
        return stuck("нет угля для горна (древесного, кокса или каменного)")
    metal = ingot[len("ingot-"):]
    code = head + metal
    held = e.get("inForge")
    if held:
        # Something already lies in the forge (12.10: a quench was cut short and the head stayed in it; the routine began a
        # new head from an ingot, the mod refused «the forge holds another workpiece» — again and again, until Михаил's agent
        # took it out by hand): take it out first — a head goes on as one in the bag (quench, temper, the haft).
        def cleared(e2, d2, msg):
            e2.pop("inForge", None)
        # All of it: 14.10 an agent had stored 16 coal into the forge's workpiece slot.
        return _take("errand-forge-out", "вынуть из горна", held, 64, forge, eid, data, bot, then=cleared,
                     gone=lambda e2, d2, msg: e2.pop("inForge", None))

    def failed(rr, c, msg):
        def put(e2, d2):
            m = re.search(r"the forge holds another workpiece: (?:game:)?([a-z0-9-]+)", msg or "")
            if m:
                e2["inForge"] = m.group(1)          # taken out at the next look
                e2["aside"] = time.time() + 5
                return
            e2["forgeAside" if soft else "aside"] = time.time() + 300
            e2["forgeFail"] = (msg or "")[:160]
        update(data, bot, eid, put)
    def forged(rr, c, msg):
        if "the forge holds another workpiece" in (msg or ""):
            return failed(rr, c, msg)       # taken out at the next look (fine below)

        # Hot off the anvil: no quench counts before it has cooled (COOL_S); the next head is forged meanwhile.
        def put(e2, d2):
            now = time.time()
            e2["hot"] = [t for t in (e2.get("hot") or []) if now - float(t) < COOL_S][-7:] + [round(now, 1)]
            e2.pop("forgeFail", None)
        update(data, bot, eid, put)
    # Another piece left in the forge (a head whose quench a server restart cut short) is taken out by the errand itself:
    # not a failure counted towards the routine's half-hour aside (15.10 00:21 three restarts in a row did that).
    return r.Deed("errand-smith", "выковать головку: %s" % code,
                  ["smith", "what=" + ingot, "recipe=" + code, "anvil=%d,%d,%d" % tuple(anvil), "forge=%d,%d,%d" % tuple(forge)],
                  ok=r"got .*" + re.escape(code), done=forged, fail=failed, fine=r"the forge holds another workpiece")
