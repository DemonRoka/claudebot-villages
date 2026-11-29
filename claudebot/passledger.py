"""Кто кому что отдал (14.11 «Проба», e72: палки и доски гуляли между жителями по кругу без цели — Забава → Гостомысл
16 палок пять раз за вечер, Гостомысл → Забава 50, 34, 16; Ярополк → Василиса → Ярополк).

Каждая законченная передача между жителями (`give` → «gave Имя N вещь») пишется в общую книгу `claudebots/pass-ledger.json`.
Коду, что раздаёт лишнее (crafttrees: место в сумке, routine.gives: просьбы соседей), книга говорит две вещи:
  - полученное недавно — не «лишнее» получателя для кода, что раздаёт сам (агент своё полученное отдать третьему вправе: e5, 24.11);
  - тому, кто сам недавно отдал эту вещь, она назад не отдаётся.
"""
import json
import jsonio
import os
import re
import time

TTL = 3 * 3600
GAVE = re.compile(r"\bgave (\S+) (\d+) ([a-z][a-z0-9\-:]*)\b")
MAX = 300


def _path(data):
    return os.path.join(data, "claudebots", "pass-ledger.json")


def _load(data):
    return jsonio.read(_path(data), [], kind=list)


def _names(data):
    bots = jsonio.read(os.path.join(data, "claudebots", "bots.json"), {}, kind=dict)
    return {str(b.get("name") or "").casefold(): b.get("id") for b in bots.get("bots") or []}


def note(data, giver, e):
    """A finished give event (the giver's own) goes into the book when it was to a resident. True when written.
    A failed give lets go of the wants the giver set out to carry (carry_reason claims one before the give is sent: a give
    that fell on «nothing in my bag» must not keep the others off the want for 20 min — 17.11 review of e155)."""
    if e.get("type") == "task" and e.get("do") == "give" and e.get("state") == "failed":
        try:
            import village
            village.drop_carrier(data, giver)
        except Exception:      # noqa: BLE001 — the book must never stop a give
            pass
        return False
    if e.get("type") != "task" or e.get("do") not in ("give", "seq") or e.get("state") != "done":
        return False                        # (a room's give is a seq: «1.give: gave Забава 3 stick»)
    m = GAVE.search(str(e.get("msg") or ""))
    if not m:
        return False
    to = _names(data).get(m.group(1).strip().casefold())
    if to is None or str(to) == str(giver):
        return False                        # a player's, or its own: not a pass between residents
    now = time.time()
    rows = [r for r in _load(data) if now - float(r.get("t") or 0) < TTL]
    # by: the body's own give (the routine's order, «r…») or the resident's own (24.11 «Тест-100» e18/e20: «палки ушли сами,
    # без моего приказа» — turn_line names which)
    by = "тело" if str(e.get("id") or "").startswith("r") else "сам"
    rows.append({"t": round(float(e.get("t") or now), 1), "from": giver, "to": to, "code": m.group(3), "n": int(m.group(2)),
                 "by": by})
    try:
        jsonio.write(_path(data), rows[-MAX:], makedirs=False)
    except OSError:
        return False
    return True


def received(data, bot, within=TTL):
    """{code: n} the resident was given by other residents within `within` seconds."""
    now, out = time.time(), {}
    for r in _load(data):
        if str(r.get("to")) == str(bot) and now - float(r.get("t") or 0) < within:
            out[r["code"]] = out.get(r["code"], 0) + int(r.get("n") or 0)
    return out


# Words of a talk on things that changed hands («отдал», «верни», «чьи», «откуда»): the turn shows the book's lines then
TALK_RX = re.compile(r"отда|(?<![а-яё])дал|переда|верн|(?<![а-яё])чь[иеяю]|откуда|получил|принес|принёс|ушл[иао]|пропал", re.I)
TURN_WITHIN = 3600


def _ru(code):
    try:
        import scene
        return scene.ru_name(code, "item") or code
    except Exception:      # noqa: BLE001
        return code


def turn_line(data, me, batch=None, within=TURN_WITHIN, cut=8):
    """One line of the resident's passes of the last hour, from the book (exact): what it got and from whom, what it gave
    and to whom, its body's own gives marked — or "". batch: the turn's events; given, the line is only for a turn whose
    talk is on things that changed hands (TALK_RX). 24.11 «Тест-100» e18: Голуба «сухой травы у меня семь, не помню,
    откуда шесть», Нечай «кремень тебе отдал, два» then «ушёл один», Велена did not know the village's rule gave her sticks —
    each answered from memory; the book knew."""
    if batch is not None and not any(e.get("type") in ("chat", "say") and TALK_RX.search(str(e.get("text") or ""))
                                     for e in batch):
        return ""
    now = time.time()
    names = {v: k for k, v in _names(data).items()}
    who = lambda i: (str(names.get(i) or i)).capitalize()      # noqa: E731
    parts = []
    for r in reversed(_load(data)):
        if now - float(r.get("t") or 0) > within:
            break
        at = time.strftime("%H:%M", time.localtime(float(r.get("t") or 0)))
        what = "%s ×%d" % (_ru(r.get("code")), int(r.get("n") or 0))
        if str(r.get("to")) == str(me):
            parts.append("%s от %s: %s%s" % (at, who(r.get("from")), what,
                                           " (его тело само)" if r.get("by") == "тело" else ""))
        elif str(r.get("from")) == str(me):
            parts.append("%s ты → %s: %s%s" % (at, who(r.get("to")), what,
                                             " (отдало твоё тело само, не ты)" if r.get("by") == "тело" else ""))
        if len(parts) >= cut:
            break
    if not parts:
        return ""
    return ("Передачи за час (журнал передач, точно; о передачах говори по нему, не по памяти; в деревне всё общее — это "
            "для дела, не долги): " + "; ".join(reversed(parts)) + ".")


def gave_us(data, me, other, code, within=TTL):
    """True when `other` gave `me` this code (the same item, any turning) within `within` seconds."""
    base = re.sub(r"-(north|east|south|west|up|down|ud|ns|we)$", "", str(code))
    now = time.time()
    for r in _load(data):
        if str(r.get("from")) == str(other) and str(r.get("to")) == str(me) and now - float(r.get("t") or 0) < within \
                and re.sub(r"-(north|east|south|west|up|down|ud|ns|we)$", "", str(r.get("code"))) == base:
            return True
    return False


# ---- a give the agent orders itself (15.11 «Проба», e135: Ярополк → Лука «двенадцать брёвен отдал», Лука → Ярополк «двенадцать
# брёвен тебе вернул»; Путята → Гостомысл 9 палок, «больше не носи мне»; Путята → Забава 17 палок: the code's own gives read this
# book, the agent's `give` did not) ----

# A word asking a thing back («верни», «отдай мне», «дай»): only then does it go back to the one who gave it (e12, 24.11)
BACK_ASK_RX = re.compile(r"(?<![а-яё])(?:верни|вернёшь|вернешь|вернуть|отдай|отдать|отдашь|дай|дайте|передай|принеси|нужен|нужна|нужно|нужны)", re.I)
BACK = 90 * 60          # the one who gave us this thing: not given it back for so long
ONWARD = 20 * 60        # (no longer a refusal of the agent's give, e5 24.11; kept for readers of the name)
AGAIN = 20 * 60         # the same thing to the same one again: not before this


def _is(code, spec):
    """A ledger's code (log-placed-maple-ud) against a word of an order (log, =log-placed-maple-ud, stick)."""
    spec = str(spec or "").strip().lstrip("=")
    code = str(code or "")
    return bool(spec) and (code == spec or code.startswith(spec + "-"))


def order_specs(order):
    """The words of what an order gives: [code…] from list=a:n,b and what=."""
    out = []
    for part in str(order.get("list") or "").split(","):
        w = part.split(":")[0].strip()
        if w:
            out.append(w)
    if order.get("what"):
        out.append(str(order["what"]))
    return out


def _want(data, to, spec):
    """The open want of resident `to` this word of a give meets (village.want_for), or None."""
    try:
        import village
        return village.want_for(data, to, [spec])
    except Exception:      # noqa: BLE001 — the book must never stop a give
        return None


def carry_reason(data, me, order, refuse=True):
    """A give to a resident that meets its open want: the want gets its one carrier — this giver (village.claim_want), or,
    when another resident carries it now, the words of a refusal naming who carries it (refuse=False: the code's own give —
    no refusal, the claim only). None: it goes."""
    to = _names(data).get(str(order.get("player") or "").strip().casefold())
    if to is None or str(to) == str(me):
        return None
    names = {v: k for k, v in _names(data).items()}
    try:
        import village
        for spec in order_specs(order):
            w = village.want_for(data, to, [spec])
            if w is None:
                continue
            c = village.claim_want(data, w["id"], me, str(names.get(me) or me).capitalize())
            if c and str(c.get("bot")) != str(me) and refuse:
                return ("не отправлено: заявку №%s (%s просит %s ×%s) несёт %s — взялся %d мин назад; двое одно не носят. "
                        "Тебе его не ждать: займись своим; не донесёт — заявка через 20 мин станет ничьей"
                        % (w["id"], str(names.get(to) or to).capitalize(), w.get("item"), w.get("n"),
                           str(c.get("name") or c.get("bot")), (time.time() - float(c.get("at") or 0)) // 60))
    except Exception:      # noqa: BLE001 — the book must never stop a give
        return None
    return None


def asked(data, me, other, within=AGAIN, now=None, words=None):
    """True when resident `other` spoke to `me` directly (a private line, or one by name) within `within` seconds: the
    give that follows is an answer to its asking, not one unasked (e194, 17.11 «Проба»: Ярополк «три оставшихся зерна ржи
    отдай мне, все» — and Марфа's give was refused «без его просьбы не носят» twice; she told him «система не пускает»)."""
    now = now or time.time()
    names = {v: k for k, v in _names(data).items()}
    mine = str(names.get(me) or "").casefold()
    path = os.path.join(data, "claudebots", str(me), "events.jsonl")
    for line in reversed(jsonio.tail_lines(path, size=262144)):
        if '"chat"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if now - float(e.get("t") or 0) > within:
            break
        if e.get("type") != "chat" or str(e.get("fromBot")) != str(other):
            continue
        if e.get("toBot") is True or e.get("private") or (mine and mine in str(e.get("text") or "").casefold()):
            if words is None or words.search(str(e.get("text") or "")):
                return True
    return False


def block_reason(data, me, order, now=None):
    """Why an agent's give to a resident must not go (a words' refusal), or None: the neighbour gave this very thing to us
    lately (it would only go back and forth), we gave them the same lately (once is enough), or a neighbour just gave it to
    us (it is not ours to pass on round the ring; they will ask the one who gave)."""
    to = _names(data).get(str(order.get("player") or "").strip().casefold())
    if to is None or str(to) == str(me):
        return None                          # a player, or none known: things go as asked
    now = now or time.time()
    rows = [r for r in _load(data) if now - float(r.get("t") or 0) < BACK]
    names = {v: k for k, v in _names(data).items()}
    who = lambda i: (str(names.get(i) or i)).capitalize()      # noqa: E731
    # The receiver asked the giver itself lately (in words, to it): «again» is its asking answered — the remainder of a give
    # that fell short, or more of it (e194). Back to the one who gave it, or onward round the ring, stays refused.
    was_asked = None
    for spec in order_specs(order):
        # A give that meets the receiver's own open want (заявка) is the asked thing coming, not a ring: back to the one who
        # gave it us, or on from a neighbour, it goes (16.11 «Проба» e155/e166: Лука's sticks for Ярополк, «назад не
        # пускают: ты дал их мне недавно», and two flints «по заявке» for Марфа — «ты же мне их недавно дала»; the sticks
        # then went round Лука, Марфа, Ярополк for two hours). Its one carrier is judged by carry_reason.
        if _want(data, to, spec) is not None:
            continue
        for r in rows:
            age = now - float(r.get("t") or 0)
            # The same thing to the same neighbour another brought a moment ago, unasked: once is enough (19:48 Гостомысл
            # and 19:49 Путята, «шестнадцать палок отдал, как просила» — both to Забава, for one asking).
            if _is(r.get("code"), spec) and str(r.get("to")) == str(to) and str(r.get("from")) not in (str(me), str(to)) \
                    and age < AGAIN:
                if was_asked is None:
                    was_asked = asked(data, me, to, now=now)
                if was_asked:
                    continue
                return ("не отправлено: %s уже принёс %s %s %d мин назад — второй раз то же не носят; нужно ещё — пусть "
                        "попросит (заявка), ответишь" % (who(r.get("from")), who(to), r["code"], age // 60))
        for r in rows:
            age = now - float(r.get("t") or 0)
            if not _is(r.get("code"), spec):
                continue
            if str(r.get("from")) == str(to) and str(r.get("to")) == str(me):
                # Asked back in words («верни», «отдай мне») it goes back: 24.11 «Тест-100» e12 — Вышата's knife, given by the
                # body by mistake, «верни, пожалуйста»
                if asked(data, me, to, now=now, words=BACK_ASK_RX):
                    continue
                # (no «верни» taught: in a village all is common, nobody owes — the owner's word of 24.11)
                return ("не отправлено: %s сам отдал тебе %s %d мин назад — сразу назад тому же не носят: так вещь только "
                        "ходит туда-обратно. Это не долг: нужна ему для дела — попросит, тогда отдашь" % (who(to), r["code"],
                                                                                                       age // 60))
            if str(r.get("from")) == str(me) and str(r.get("to")) == str(to) and age < AGAIN:
                if was_asked is None:
                    was_asked = asked(data, me, to, now=now)
                if was_asked:
                    continue
                return ("не отправлено: ты уже отдал(а) %s %s ×%d %d мин назад, а за 20 мин %s ни слова тебе не сказал(а) — "
                        "второй раз то же без просьбы не носят (так вещи гуляют по кругу). Попросит тебя словами — отдашь "
                        "сразу; есть ещё — скажи %s, сколько (`bag`)"
                        % (who(to), r["code"], int(r.get("n") or 0), age // 60, who(to), who(to)))
            # What a neighbour handed us is ours to pass on, as a player passes it: no refusal «дальше по кругу не передают»
            # (24.11 «Тест-100» e5: that refusal of the agent's give — 15 residents in a night — became their own rule, «палки от
            # Мирослава дальше передать не дают», «по кругу не передаю», and the sticks for the village's pots stood still). The
            # ring of e72 was the code's own gives: crafttrees.spare and the unload keep what was just received (received).
    return None
