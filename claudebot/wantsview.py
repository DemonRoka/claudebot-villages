"""The village's requests («заявки», wants on the board) in the words of a resident's turn and of the `заявки` command.

15.11 «Проба» e142: Забава «сено 14 штук по заявке 158» — «где стройка и кто её ведёт? Недостроя я не вижу», Гостомысл «не знаю,
где стройка», письмо тому, кого нет в мире; сено так и лежало у неё в сумке полдня. Заявка 158 была её же просьбой
(`routine.hut`: «на кровлю и лежанку»), а в строке хода стояло «прошу у соседей №158: hay-normal ×14 — на кровлю и лежанку»:
ни для какой постройки, ни где она. Теперь просьба несёт стройку и точку (village.post_want site=), а ход и команда говорят:
чья она, для чего, где, сколько у тебя есть и что сделать — свою просьбу, чьё сено у тебя в сумке, закрывает владелец
(`need done N`), чужую выполняют `give player=<кто> list=<код>:<сколько>`.

    rows(data, bot, bag)        [{id, who, own, item, n, why, site, have}] of the place's open wants
    turn_line(data, bot, st)    the turn's fact lines (only a want the bag can meet, or an own one the bag already holds)
    listing(data, bot, st)      the `заявки` text: every open want, whose, for what, where, what to do
    gives_to(data, bot, want)   the gives for a want the board has not counted yet, by event id (a `give` done after the want)
"""
import re
import time

import ctl

GIVEN_SPAN = 3600
GIVE_RX = re.compile(r"gave (.+?) (\d+ [a-z][a-z0-9:-]*(?:, \d+ [a-z][a-z0-9:-]*)*)")
THING_RX = re.compile(r"(\d+) ([a-z][a-z0-9:-]*)")


def _ru(code):
    import scene
    return scene.ru_name(code, "item")


def _state_bag(st):
    b = (st or {}).get("bot") or {}
    out = {}
    for i in b.get("bag") or []:
        c = str(i.get("code") or "").split(":")[-1]
        out[c] = out.get(c, 0) + int(i.get("n") or 1)
    for h in ("right", "left"):
        try:
            from carried import hand_stack
            v = hand_stack((b.get("hands") or {}).get(h))
        except Exception:      # noqa: BLE001
            v = None
        if v:
            c = str(v["code"]).split(":")[-1]
            out[c] = out.get(c, 0) + int(v.get("n") or 1)
    return out


def _have(bag, item):
    import routine
    rx = routine.want_rx(item)
    try:
        return sum(n for c, n in bag.items() if re.search(rx, c))
    except re.error:
        return 0


def _name_of(data, bot):
    try:
        import scene
        for b in scene.entries(data):
            if str(b.get("id")) == str(bot):
                return str(b.get("name") or bot)
    except Exception:      # noqa: BLE001
        pass
    return str(bot)


def rows(data, bot, bag=None):
    import village
    out = []
    for w, _vid in village.open_wants(data, bot):
        item = str(w.get("item") or "")
        if item.startswith("dig:") or not item:
            continue                                # (the crafter's digging plans: not a thing to hand over)
        c = village.want_carrier(w)
        out.append({"id": w.get("id"), "who": w.get("name") or _name_of(data, w.get("for")), "whoid": w.get("for"),
                    "own": str(w.get("for")) == str(bot), "item": item, "n": int(w.get("n") or 0), "why": w.get("why") or "",
                    "site": village.want_site_words(w), "have": _have(bag or {}, item) if bag is not None else None,
                    "at": w.get("at"),
                    # its one carrier (village.claim_want): «mine» — this resident carries it, a name — another does
                    "carrier": None if not c else ("mine" if str(c.get("bot")) == str(bot) else str(c.get("name") or c.get("bot")))})
    return out


def _carried(r):
    """The want's carrier in words for its asker and for the others, "" when none carries it."""
    c = r.get("carrier")
    if not c:
        return ""
    if r["own"]:
        return " Несёт тебе %s — жди от него, другим не повторяй." % ("ты сам(а)" if c == "mine" else c)
    if c == "mine":
        return " Несёшь ты (взялся) — донеси всё: `give player=%s list=%s:%d`." % (r["who"], r["item"], r["n"])
    return " Несёт %s — не носи второй раз." % c


def _where(r):
    return ("; для постройки: " + r["site"]) if r["site"] else ""


def _own(r):
    name = _ru(r["item"]) if re.fullmatch(r"[a-z][a-z0-9:-]*", r["item"]) else r["item"]
    s = "Твоя заявка №%s: %s ×%d%s%s." % (r["id"], name, r["n"], (" — " + r["why"]) if r["why"] else "", _where(r))
    if r["have"]:
        s += (" У тебя в сумке уже %d: это твоё, не чужое — неси на свою стройку сам(а)%s, отдавать некому; "
              "хватило — сними заявку (`need done %s`)." % (r["have"], (" (" + r["site"] + ")") if r["site"] else "", r["id"]))
    return s + _carried(r)


def _other(r):
    name = _ru(r["item"]) if re.fullmatch(r"[a-z][a-z0-9:-]*", r["item"]) else r["item"]
    head = "%s просит (заявка №%s): %s ×%d%s%s." % (r["who"], r["id"], name, r["n"], (" — " + r["why"]) if r["why"] else "",
                                                  _where(r))
    if r.get("carrier") and r["carrier"] != "mine":
        return head + _carried(r)
    if r.get("carrier") == "mine":
        return head + " У тебя есть %d.%s" % (r["have"] or 0, _carried(r))
    return head + (" У тебя есть %d — если не нужно самому: `give player=%s list=%s:%d` (так ты возьмёшься её нести — "
                   "одна заявка, один несущий), потом скажи ему, что отдал." % (r["have"], r["who"], r["item"],
                                                                            min(r["have"], r["n"])))


def turn_line(data, bot, st=None):
    """Lines for the turn, only where it matters now: an own want whose thing the bag holds already (the hay of e142), a
    neighbour's want the bag can meet. At most 2 of the neighbours'; "" when there is nothing."""
    bag = _state_bag(st)
    lines = []
    others = []
    for r in rows(data, bot, bag):
        if r["own"] and r.get("carrier") and r["carrier"] != "mine":
            lines.append(_own(r))                   # who brings it, for the asker too (e155)
            continue
        if not r["have"] and r.get("carrier") != "mine":
            continue
        if r["own"]:
            lines.append(_own(r))
        elif r.get("carrier") and r["carrier"] != "mine":
            continue                                # another carries it: not this resident's to bring
        elif not r["item"].startswith("food"):
            others.append(r)
    lines += [_other(r) for r in others[:2]]
    return " ".join(lines)


def listing(data, bot, st=None):
    """The `заявки` text: every open want of the place, the oldest first."""
    bag = _state_bag(st)
    rs = rows(data, bot, bag)
    if not rs:
        return "Заявок в деревне сейчас нет."
    out = ["Заявки деревни (кто просит, что, для чего и где; сколько у тебя):"]
    for r in rs[:12]:
        name = _ru(r["item"]) if re.fullmatch(r"[a-z][a-z0-9:-]*", r["item"]) else r["item"]
        tail = ""
        if r["own"]:
            tail = " — твоя" + ("; в сумке уже %d, неси на стройку сам(а)" % r["have"] if r["have"] else "")
        elif r.get("carrier") and r["carrier"] != "mine":
            tail = " — несёт %s" % r["carrier"]
        elif r["have"]:
            tail = " — у тебя есть %d: `give player=%s list=%s:%d`%s" % (r["have"], r["who"], r["item"], min(r["have"], r["n"]),
                                                                        "; несёшь ты" if r.get("carrier") == "mine" else "")
        out.append("- №%s %s: %s ×%d%s%s%s" % (r["id"], r["who"], name, r["n"], (" — " + r["why"]) if r["why"] else "",
                                              _where(r), tail))
    out.append("Отдал — `заявки отдано N` (закроет заявку, если отдача прошла); своя больше не нужна — `need done N`.")
    return "\n".join(out)


def gives_to(data, bot, want, now=None):
    """[(event id, n)] of the gives the bot made for this want and the board has not counted: its own `give` events done
    («gave Забава 14 hay-normal») newer than the want (posted, or reposted, before them), to its asker, of exactly its thing
    (the code, or the code with the way a block faces), whose id is not among the want's receipts (an automatic delivery
    keeps the id of its order there: deliveries.apply_want)."""
    import scene
    now = time.time() if now is None else now
    who, code = str(want.get("name") or ""), str(want.get("item") or "")
    since = max(float(want.get("at") or 0), now - GIVEN_SPAN)
    done = {str(r) for r in want.get("receipts") or []}
    exact = re.compile(r"^" + re.escape(code) + r"(?:-(?:ud|ns|we|north|south|east|west|up|down))?$")
    out = []
    for e in scene.tail_lines(scene.events_path(data, bot), 300000):
        if e.get("type") != "task" or e.get("state") != "done" or e.get("do") not in ("give", "seq") \
                or float(e.get("t") or 0) <= since or not e.get("id") or str(e["id"]) in done:
            continue
        n = 0
        for name, things in GIVE_RX.findall(str(e.get("msg") or "")):
            if name.strip().casefold() == who.casefold():
                n += sum(int(k) for k, c in THING_RX.findall(things) if exact.match(c.split(":")[-1]))
        if n:
            out.append((str(e["id"]), n))
    return out
