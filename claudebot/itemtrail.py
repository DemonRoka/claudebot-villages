"""Where a thing went: «где вещь пила» / `whereis пила` — the trail of one thing from the residents' hand-over journals
(18.11 «Проба», e213 and e228).

e213: the village saw was lost; Лука, Василиса, Марфа and Ярополк each said from memory who had it last («по записям
у Василисы», «отдавала Ярополку», «оставил у дерева»), nobody looked. The journals (handlog.py: every give, got, put on a
store and dropped, as the mod's task results say) show Василиса gave it to the player at 18:48.
e228: Путята gave Ульяне a basket (`gave Ульяна 1 basket-normal-reed`, `got 1 … from Путята` — it came), her body put it on
her back, and she «не видит корзину в сумке»: a bag worn is no line of the bag list.

lines(data, what) -> [line]: the bags worn that match, and the last hand-overs of the thing, newest last, each with who,
to whom, how many and when; the end says what the trail does not know. The present places (stores, bags, players) are
`stocks.describe`'s — whereis prints them first.
"""
import os
import time

import ctl
import handlog
import stocks

SHOW = 8                    # hand-overs told, the newest
KINDS = ("gave", "got", "stored", "dropped", "ate")


def _clock(t):
    return time.strftime("%H:%M", time.localtime(t))


def trail(data, what, now=None):
    """[(t, text)] of the hand-overs of the things matching `what` (a code part, as stocks.normalize makes it), oldest
    first: «Василиса → PlayerA (игрок): saw-tinbronze ×1»."""
    return [(t, s) for t, s, _ in _trail(data, what, now)]


def _trail(data, what, now=None):
    """[(t, text, holder)]: as trail, and who held the thing after that row (a name; None where it is no new holder)."""
    now = time.time() if now is None else now
    bots = ctl.bots_list()
    names = {str(b.get("name") or "").casefold() for b in bots}
    # An agent's question (storeknow.words): its own journal only — the hand-overs between others are not its to know,
    # what they hold now least of all (23.11); what was given to it is its own «got». The admin sees every journal.
    viewer = stocks.scope_key()
    rows = []
    for b in bots:
        if viewer is not None and str(b.get("id")) != str(viewer):
            continue
        me = str(b.get("name") or b.get("id"))
        for r in handlog._load(data, b["id"]):
            if r.get("k") not in KINDS or now - float(r.get("t") or 0) > handlog.KEEP \
                    or not stocks.matches(str(r.get("code") or ""), what):
                continue
            who = str(r.get("who") or "")
            code, n, k = r["code"], int(r.get("n") or 1), r["k"]
            if k == "gave":
                rows.append((r["t"], "%s → %s%s: %s ×%d" % (me, who, "" if who.casefold() in names else " (игрок)", code, n), who))
            elif k == "got" and (viewer is not None or who.casefold() not in names):   # (else told by the giver's own journal)
                rows.append((r["t"], "%s%s → %s: %s ×%d" % (who, "" if who.casefold() in names else " (игрок)", me, code, n), me))
            elif k == "stored":
                rows.append((r["t"], "%s убрал(а) на склад %s (что знаешь о нём — строка выше)" % (me, code), None))
            elif k == "dropped":
                rows.append((r["t"], "%s положил(а) на землю %s ×%d" % (me, code, n), None))
            elif k == "ate":
                rows.append((r["t"], "%s съел(а) %s" % (me, code), None))
    rows.sort(key=lambda x: x[0])
    return rows


def worn(data, what):
    """[text] of the bags worn on the back that match: not in the bag list, but carried."""
    import efficiency
    out = []
    for b in ctl.bots_list():
        st = stocks._read(os.path.join(data, *b["state"].split("/"))) if b.get("state") else None
        for w in efficiency.worn((st or {}).get("bot") or {}):
            if stocks.matches(w["code"], what):
                out.append("%s: %s надета на спину (это не сумка в списке, а носимое)" % (b.get("name"), w["code"]))
    return out


def check_line(data, what, now=None):
    """One line that sets the newest hand-over against the stores' census now, or '' when they agree or nothing is known.

    e243 (19.11 22:50, and 20.11 16:43 again): «по журналу пила в кувшине» — Лука's journal said the saw went to the player,
    the census listed it in a jug, Марфа's take there «no matching items»; each told the other's half as the whole. The census
    is a snapshot of a minute and the journal sees only residents' hands: when they differ, neither is to be told as a fact."""
    now = time.time() if now is None else now
    try:
        rows = _trail(data, what, now)
        if not rows or rows[-1][2] is None:
            return ""
        t, _, holder = rows[-1]
        held = stocks.where(what, None, data, kinds=("store", "bot"))
    except Exception:      # noqa: BLE001 — no census, no verdict
        return ""
    if any(h["kind"] == "bot" for h in held):
        return ""               # a resident's bag holds it: the journal and the eyes agree
    if held:
        h = held[0]
        age = stocks.ago(h.get("t")) if h.get("t") else "давно"
        return ("СВЕРКА: журнал последним ставит вещь на руки «%s» (%s), а ты знаешь её в «%s» (%s) — одно из двух устарело или "
                "её положили обратно. Ни то, ни другое не говори как факт: подойди и загляни в этот сосуд сам; если take ответит "
                "«no matching items» — вещи там уже нет, второй раз take не шли и сосуд не называй. "
                "Не нашёл(ла) — вещь у «%s» или у игрока, который её брал: спроси его."
                % (holder, _clock(t), h.get("where"), age, holder))
    if stocks.scope_key() is not None:      # (an agent's question: what it has not looked into it does not know)
        return ("СВЕРКА: в твоей сумке и в хранилищах, что ты видел(а), вещи нет; последним по твоему журналу она у «%s» (%s). "
                "Спроси его; в хранилищах, куда не заглядывал(а), она тоже может быть." % (holder, _clock(t)))
    return ("СВЕРКА: в складах и сумках жителей вещи нет; последним по журналу она у «%s» (%s). Ищи у него и на земле, "
            "не по складам." % (holder, _clock(t)))


def lines(data, what, now=None):
    """The lines for whereis, or []."""
    now = time.time() if now is None else now
    what = stocks.normalize(what)
    out = list(worn(data, what))
    rows = trail(data, what, now)
    if rows:
        ago = lambda t: "%d мин назад" % ((now - t) // 60) if now - t < 5400 else "%.1f ч назад" % ((now - t) / 3600)   # noqa: E731
        out.append("По %s (не по памяти; за %d ч): " % ("твоему журналу передач" if stocks.scope_key() is not None
                                                        else "журналам передач жителей", handlog.KEEP // 3600)
                   + "; ".join("%s %s (%s)" % (_clock(t), s, ago(t)) for t, s in rows[-SHOW:]) + ".")
        if stocks.scope_key() is not None:      # (an agent: others' bags it does not see)
            out.append("Новейшее — последним. Что у кого в сумке, ты не видишь: спроси того, кому отдано, или посмотри на "
                       "земле (`где <что>`).")
        else:
            out.append("Новейшее — последним. Кому отдано, у того в строке сумок выше вещи нет — значит она надета на спину, "
                       "убрана на склад или отдана дальше; журнал дальше не видит: спроси того, кому отдано, или посмотри на "
                       "земле (`где <что>`).")
        verdict = check_line(data, what, now)
        if verdict:
            out.append(verdict)
    elif not out:
        out.append("В %s за %d ч этой вещи нет." % ("твоём журнале передач" if stocks.scope_key() is not None
                                                    else "журналах передач жителей", handlog.KEEP // 3600))
    return out
