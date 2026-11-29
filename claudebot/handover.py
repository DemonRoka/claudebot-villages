"""Отдать, когда у получателя полна сумка (23.10, лаборатория «к железу», 11:28: трое жителей по очереди не смогли
отдать старосте Всеволоду сухую траву для обжига — «Всеволод's bag is full: nothing handed over», трава осталась у них, и
каждый писал ему «освободи место»).

Как игрок: не влезло в руки — положил на общий склад и сказал, где лежит. bot.py (WRAPPER в brains.py) после `give`
зовёт after_give(): итог «… bag is full» — то, что не отдано, тело само относит на склад посёлка (как `putaway`: туда,
где такая же уже лежит, иначе в ближний склад), получателю — личное слово «положил(а) … в сундук у x y z», в
brain/handovers.jsonl — запись, по которой проверка слов и проверка дела засчитывают это как отданное, с местом.
Мод не меняется: в мешок получателю — как было; что его сумка не взяла, остаётся у дающего (14.10 e85: у ног пропадало).
"""
import json
import os
import re
import time

import ctl

PUT_WAIT = 120              # the walk to the store and the put, waited for in the give's own step
FULL_RX = re.compile(r"'s bag is full")
RECENT = 900                # handovers to the store looked at by the checks: the last 15 minutes


def _order(out):
    """The give order as sent (bot.py printed «sent aN to bot M: {json}»)."""
    m = re.search(r"\bsent ([a-z]\w*\d)[^:]*: (\{.*\})", out)
    if not m:
        return None, None
    try:
        return m.group(1), json.loads(m.group(2))
    except ValueError:
        return m.group(1), None


def _wanted(order):
    """[(code, n)] the give asked for."""
    items = order.get("items")
    if items is None and order.get("list"):
        items = [p.strip() for p in str(order["list"]).split(",") if p.strip()]
    if items is None:
        return [(str(order.get("what") or "").lstrip("="), int(order.get("n") or 1))]
    out = []
    for t in items:
        if isinstance(t, (list, tuple)) and t:
            out.append((str(t[0]).lstrip("="), int(t[1]) if len(t) > 1 and str(t[1]).isdigit() else 1))
        elif isinstance(t, dict):
            out.append((str(t.get("what") or "").lstrip("="), int(t.get("n") or 1)))
        else:
            m = re.match(r"^(.*?)(?:\s*[x×*:]\s*|\s+)(\d+)$", str(t).strip())
            out.append((m.group(1).lstrip("="), int(m.group(2))) if m else (str(t).lstrip("="), 1))
    return [(c, n) for c, n in out if c]


def _handed(out, who):
    """{code: n} handed into the hands by the give («gave Всеволод 4 drygrass, 2 stick»)."""
    got = {}
    for m in re.finditer(r"\bgave %s ([^;|\n]+)" % re.escape(who), out):
        for p in m.group(1).split(", "):
            mm = re.match(r"(\d+) (\S+)", p.strip())
            if mm:
                got[mm.group(2).lstrip("=")] = got.get(mm.group(2).lstrip("="), 0) + int(mm.group(1))
    return got


def _bag(data, bot):
    s = ctl.read_json(os.path.join(data, "claudebots", str(bot), "state.json")) or {}
    out = {}
    for i in (s.get("bot") or {}).get("bag") or []:
        out[i.get("code") or ""] = out.get(i.get("code") or "", 0) + int(i.get("n") or 1)
    return out


def _matches(code, want):
    return code == want or code.startswith(want + "-") or (len(want) > 3 and want in code)


def after_give(data, bot, out, put=None, tell=None):
    """After a give: its receiver's bag was full — the rest to the store, the receiver told where. None (nothing to do)
    or the lines for the agent. put(code, n) -> «put N items into the container at x y z» or a reason (tests give
    their own); tell(who, text)."""
    if not FULL_RX.search(out or ""):
        return None
    _oid, order = _order(out)
    if not order or not order.get("player"):
        return None
    m = re.search(r"([^\s:;(]+)'s bag is full", out)          # the name as the mod has it (NameOf)
    who = m.group(1) if m else str(order["player"])
    handed = _handed(out, who)
    asked = _make_room(data, bot, who, order)
    time.sleep(0.5 if put is None else 0)               # (the bag in state.json after the give)
    bag = _bag(data, bot)
    put = put or _put
    tell = tell or _tell
    done, failed = [], []
    for want, n in _wanted(order):
        left = n - sum(k for c, k in handed.items() if _matches(c, want))
        carried = sum(k for c, k in bag.items() if _matches(c, want))
        k = min(left, carried)
        if k <= 0:
            continue
        code = max((c for c in bag if _matches(c, want)), key=lambda c: bag[c])
        res = put(code, k) or ""
        puts = re.findall(r"\bput (\d+) items? into the container at (-?\d+ -?\d+ -?\d+)", res)
        if sum(int(p[0]) for p in puts) > 0:
            done.append((code, sum(int(p[0]) for p in puts), puts[-1][1]))
        else:
            why = (re.search(r"\[\w+ \S+ (?:stopped|failed)\] ([^\n]*)", res) or re.search(r"\b(skipped [^;|]*)", res)
                   or re.search(r"(нельзя[^\n]*)", res))
            failed.append((code, k, (why.group(1)[:160] if why else res.strip()[-160:]) or "склада нет"))
    if not done and not failed:
        return None
    lines = []
    if done:
        where = done[-1][2]
        things = ", ".join("%d %s" % (n, _ru(c)) for c, n, _ in done)
        text = "%s, у тебя сумка полна — положил(а) %s в сундук на складе у %s, возьми там." % (who, things, where)
        try:
            tell(who, text)
        except Exception:      # noqa: BLE001
            pass
        _note(data, bot, who, done)
        lines.append("Сумка у %s полна: не влезшее положено на склад — %s (сундук у %s); %s сказано, где лежит. Это "
                     "считается отданным; говори «положил(а) на склад у …», не «отдал(а) в руки»." % (
                         who, ", ".join("%s ×%d" % (c, n) for c, n, _ in done), where, who))
    for c, k, why in failed:
        if asked:
            lines.append("Сумка у %s полна, и на склад %s ×%d не легло (%s): вещи у тебя. %s сам(а) уберёт из сумки "
                         "лишнее (цветы, землю, семена деревьев) — отдай снова через пару минут (или положи сам(а): putaway %s)."
                         % (who, c, k, why, who, c))
        else:
            lines.append("Сумка у %s полна, и на склад %s ×%d не легло (%s): вещи у тебя — скажи %s, где взять, или "
                         "положи сам(а) (putaway %s)." % (who, c, k, why, who, c))
    return "\n".join(lines)


def _make_room(data, bot, who, order):
    """The receiver, a resident, makes room: its body sheds its junk before the next give (bagjunk.py). True if asked."""
    try:
        import bagjunk
        rid = next((b.get("id") for b in ctl.bots_list() if str(b.get("name") or "").lower() == str(who).lower()
                    or str(b.get("id")) == str(order.get("player"))), None)
        if rid is None or str(rid) == str(bot):
            return False
        bagjunk.request(data, rid, bot, ", ".join(c for c, _ in _wanted(order)))
        return True
    except Exception:      # noqa: BLE001
        return False


def _ru(code):
    try:
        import scene
        return scene.ru_name(code) or code
    except Exception:      # noqa: BLE001
        return code


def _note(data, bot, who, done):
    path = os.path.join(data, "claudebots", str(bot), "brain", "handovers.jsonl")
    try:
        with open(path, "a", encoding="utf-8") as f:
            for c, n, where in done:
                f.write(json.dumps({"t": round(time.time(), 1), "to": who, "code": c, "n": n, "at": where},
                                   ensure_ascii=False) + "\n")
    except OSError:
        pass


def recent(data, bot, since=None):
    """[{t, to, code, n, at}] of its handovers to the store (the receiver's bag full) since `since` (15 minutes back)."""
    since = time.time() - RECENT if since is None else since
    out = []
    try:
        with open(os.path.join(data, "claudebots", str(bot), "brain", "handovers.jsonl"), encoding="utf-8") as f:
            for line in f.readlines()[-50:]:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if float(r.get("t") or 0) >= since:
                    out.append(r)
    except OSError:
        pass
    return out


def verdict(data, bot, e):
    """A plain-words verdict on an order's end that its own words hide, or None (brains._deed_check puts it in e)."""
    import crushwork            # (its chain stores too: its own one line of the whole, e485)
    return crushwork.verdict(e) or store_verdict(data, bot, e) or fire_verdict(e) or no_fire_verdict(e)


NO_FIRE_RX = re.compile(r"workplace \w+/firepit: (.*?)(?:; no usable alternative found|$)")


def no_fire_verdict(e):
    """A roast that found no fire to use (none near, or only one in another's claim — a trader's camp): said plainly what
    to do (25.10 «Железный Брод»: Ратмир's roast «is in Trader's claim … no usable alternative found», the meat on the
    ground)."""
    if e.get("type") != "task" or e.get("state") != "failed" or e.get("do") not in ("roast", "seq", "cook"):
        return None
    msg = str(e.get("msg") or "")
    m = NO_FIRE_RX.search(msg)
    if not m:
        return None
    claim = re.search(r"in ([^']+)'s claim", m.group(1))
    return ("ЖАРКИ НЕ БЫЛО — своего огня рядом нет%s: cook — разведёт свой костёр из сумки (палки, дрова, огниво) и "
            "пожарит; или поставь очаг деревни (деревня очаг здесь)." % (
                " (кострище там — в заявке «%s», оно не наше)" % claim.group(1) if claim else ""))


GAPS_RX = re.compile(r"the pit is not closed: (\d+) gaps? \(([^)]*)\)")


def fire_verdict(e):
    """The lighting of a charcoal pit failed: no fire at all, said so in Russian first (23.10 lab: Ратмир's «розжиг ямы …
    2.charcoal: FAILED the pit is not closed: 2 gaps (…)» — he told the elder the fire had gone into the walls and the
    maples)."""
    if e.get("type") != "task" or e.get("state") not in ("done", "failed"):
        return None
    msg = str(e.get("msg") or "")
    if not (e.get("do") == "charcoal" or re.search(r"\b\d+\.charcoal: FAILED", msg)):
        return None
    if e.get("do") == "charcoal" and e.get("state") != "failed":
        return None
    why = msg.split("charcoal: FAILED", 1)[-1] if "charcoal: FAILED" in msg else msg
    why = why.split("; in hand")[0].split("; bag:")[0].strip()
    m = GAPS_RX.search(why)
    if m:
        why = "яма не закрыта: щелей %s (%s) — засыпь их землёй, потом снова «яма разжечь»" % (m.group(1), m.group(2))
    elif re.search(r"lit, but", why):
        return None                         # lit — a fire there is; the rest is about the lid
    return "РОЗЖИГ НЕ ВЫШЕЛ — огня нет, ничего не горит: %s." % why[:220]


STORE_STEP = re.compile(r"\b\d+\.store: (.*?)(?= \| \d+\.\w+:|; bag:|; in hand|$)")
STORE_ORDERS = ("seq", "store", "storeall", "putaway")


def store_verdict(data, bot, e):
    """The end of putting away (putaway, storeall, a store) in plain words, or None: nothing went in — not «done» (23.10
    lab «к железу»: Всеволод's storeall «done» with every step «skipped (no store with room … within 16 m)», the bag
    16/16 — «storeall пишет готово, но сумка не пустеет»; Забава after one told the elder «трава на складе»); a part
    went in — what did and what did not. Where to then: the nearest container with room the census sees, or «the
    village has no store on its board»."""
    if e.get("type") != "task" or e.get("do") not in STORE_ORDERS or e.get("state") not in ("done", "failed"):
        return None
    msg = str(e.get("msg") or "")
    steps = STORE_STEP.findall(msg) if e.get("do") == "seq" else [msg]
    if e.get("do") == "seq" and not steps:
        return None
    put = sum(int(n) for s in steps for n in re.findall(r"\bput (\d+) items?", s))
    missed = []
    for s in steps:
        m = re.search(r"no store with room for (\S+)", s)
        if m and m.group(1) not in missed:
            missed.append(m.group(1))
        elif re.search(r"\b(skipped|nothing put|FAILED)\b", s) and not re.search(r"\bput [1-9]", s):
            mm = re.search(r"\b(?:for|of) ([a-z][\w\-]+)", s)
            if mm and mm.group(1) not in missed and not re.search(r"nothing like that in my bag", s):
                missed.append(mm.group(1))
    if not missed and put:
        return None
    if not missed and not re.search(r"\b(skipped|nothing put)\b", " ".join(steps)):
        return None
    # Nothing of the kind carried is no want of a store (25.10 e488 Горазд: soil in the hand, «nothing like that in my bag»,
    # and this said «склада с местом в 16 шагах нет; ближайший сундук с местом — 511810 116 511734 (2 м)» — the very chest
    # of the store, so he stored there again and again).
    if not missed and not put and all(re.search(r"nothing like that in my bag", s) for s in steps
                                      if re.search(r"\b(skipped|nothing put|FAILED)\b", s)):
        held = re.findall(r"in hand ([a-z][\w\-]*)", msg)         # the last: the chain's end, not a step's clipped note
        return ("НЕ ВЫШЛО — ничего не легло: такого при себе нет (склад тут ни при чём)%s; посмотри bag, что несёшь, и "
                "назови это точно (store what==код)." % ("; в руке %s" % held[-1] if held else ""))
    try:
        import layable
        itself = [layable.set_hint(c) for c in missed]
    except Exception:      # noqa: BLE001 — no hint, the old words
        itself = []
    if missed and all(itself):
        # What did not go in is a chest, a crate, a basket or a vessel: it is set down, not put away (e253)
        return "НЕ ВЫШЛО — %s." % "; ".join(itself)
    import storeknow
    with storeknow.words(data, bot):        # (room as it knows it: a chest it never opened is not said to have it)
        where = _nearest_store(data, bot)
    then = (("ближайший сундук, где ты видел(а) место, — %s (%d м): store pos=%s, и запиши его складом деревни: village "
             "store add %s 'что в нём'" % (where[0], where[1], where[0].replace(" ", ","), where[0].replace(" ", ",")))
            if where else "сундука, о котором знаешь, что в нём есть место, рядом нет — загляни (склады осмотреть рядом), поставь сундук (или найди) и запиши его складом — "
                          "village store add x,y,z 'что в нём'")
    if not put:
        return ("НЕ ВЫШЛО — ничего не легло, вещи в сумке (это не «сложил»): склада с местом в 16 шагах нет%s; %s." % (
            "" if _board_has_stores(data, bot) else ", у деревни на доске складов нет", then))
    return "Легло только %d; не легло: %s — некуда (склада с местом в 16 шагах нет); %s." % (put, ", ".join(missed), then)


def _board_has_stores(data, bot):
    try:
        import village
        b = village.load(data)
        v = village.view(b, bot=int(bot))
        return bool(v.get("stores"))
    except Exception:      # noqa: BLE001
        return True


def _nearest_store(data, bot):
    """("x y z", metres) of the nearest container with free places the census sees in the bot's place, or None."""
    try:
        import stocks
        a = stocks.area(data, stocks.area_key(data, bot)) or {}
        s = ctl.read_json(os.path.join(data, "claudebots", str(bot), "state.json")) or {}
        here = (s.get("bot") or {}).get("pos")
    except Exception:      # noqa: BLE001
        return None
    if not here:
        return None
    best = None
    for st in a.get("stores") or []:
        p = st.get("pos")
        if not p or int(st.get("free") or 0) <= 0 or st.get("kind") in stocks.NOT_STORES or st.get("kind") in ("pile", "rack"):
            continue
        d = sum((float(p[i]) - float(here[i])) ** 2 for i in range(3)) ** 0.5
        if best is None or d < best[1]:
            best = ("%d %d %d" % tuple(int(v) for v in p[:3]), d)
    return best


def _put(code, n):
    """putaway as the skill does it, waited for: the end's line."""
    import io
    import contextlib
    import macros
    try:
        order = macros.s_putaway([code], {"n": n})
    except Exception as e:      # noqa: BLE001  (macros.Fail: no store)
        return "нельзя: %s" % e
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            oid = ctl.send(order)
            ctl.wait_for(oid, PUT_WAIT)
        except ctl.Refused as e:
            print("нельзя: %s" % e)
    return buf.getvalue()


def _tell(who, text):
    import io
    import contextlib
    with contextlib.redirect_stdout(io.StringIO()):
        ctl.main(["tell", "player=" + who, text])
