"""`хочу` — the trees of skills for the agent (skilltree.py, Пакет Е 23.10; docs/skill-trees.md §4.2).

    хочу                        the trees with their marks: можно (1–2 steps), почти (a way, more steps), далеко
    хочу <цель> [N]             a look only: what there is ✓, what is missing and how it is got, the leaf now, steps
    хочу <цель> [N] да          begun as the occupation «цель» (the body leads it leaf by leaf; the soul hears the end)
    хочу стоп                   stopped
    хочу потом                  what waits after the goal (asked for, promised, the day's plan) — it begins by itself
    хочу потом <цель> [N] [для=<кто>]   checked and put into «потом»; хочу потом убрать N ['почему'] — taken off

A word that is no tree: a thing of the game (recipebook) — `дело расчёт` / `дело цель` take it; an occupation —
`занятие`. One mapping for all (skilltree.find).
"""
import re

import handles
from handles import Fail, handle

YES = ("да", "yes", "начать", "go")
STOP = ("стоп", "stop", "хватит", "отмена")


def _ctx():
    import goals
    me = handles.me()
    data = handles.data()
    # (the routine's notes of the resident, a copy for reading: what was set aside and why, so a refusal says it — 25.10
    # «не выходит отсюда» with no reason; goals.Notes)
    return data, int(me["id"]), goals.ctx_for(data, me["id"])


# The count after the goal's name: «12», «×12», «*12», «x12», «12 шт» — the agents write «×N» as the tree's plan shows it
# (30.10 Железный Брод №14: «хочу касситерит ×12 да» became «цель касситерит*1»). The letter x only after a space.
_COUNT = [re.compile(r"^(.*?)\s*[×*]\s*(\d+)(?:\s*шт\.?)?$"), re.compile(r"^(.*?)\s+[xхX]\s*(\d+)(?:\s*шт\.?)?$"),
          re.compile(r"^(.*?)\s+(\d+)(?:\s*шт\.?)?$")]


def _count(word):
    """(the goal's name, N) from «<цель> [N]» in any of its spellings; N 1 when none is given."""
    word = word.strip()
    for rx in _COUNT:
        m = rx.match(word)
        if m and m.group(1).strip():
            return m.group(1).strip(), max(1, int(m.group(2)))
    return word, 1


@handle("хочу", "[<цель> [N] [да] | стоп]", "деревца умений: посмотреть, чего не хватает для цели, и начать (огонь, жареное, удочка…)",
        aliases=("want",), help=__doc__.split("\n\n")[1])
def h_want(words, kv):
    import skilltree
    data, bot, ctx = _ctx()
    import occupation
    ws = [str(w) for w in words]
    # «от=староста»: the elder sets the goal (30.10 Железный Брод №18) — the resident does not take it off by itself, only
    # refuses it in words (occupation.setter, `цель отказ '<почему>'`)
    by = occupation.setter(kv)
    said_by = kv.get("от")                  # (the explicit one: errandguard — an errand is taken only from a line said to this resident)
    dest = kv.get("склад") or kv.get("в") or kv.get("store")
    kv = {k: v for k, v in kv.items() if k not in ("_by", "от", "склад", "в", "store")}
    if by:
        kv["_by"] = by
    if dest:
        # A destination store (goalstore.py, 16.11 «Проба»: the elder's 100 cobblestones «в сундук для стройматериалов»):
        # done when it lies there, stored as the last step
        import goalstore
        to = goalstore.resolve(data, dest)
        if to is None:
            raise Fail("склада «%s» нет на доске деревни: номер склада (village stores) или x,y,z" % dest)
        kv["_to"] = to
        _tid = (skilltree.find(_count(" ".join(ws[:-1] if ws and ws[-1].lower() in YES else ws))[0], data) or ("", ""))[1]
        _rx = skilltree._tree_rx(_tid) if _tid else None
        _no = goalstore.unfit(data, to, _rx) if _rx else None
        if _no:
            raise Fail("склад %s цели не годится: %s; выбери другой склад (сундук, сосуд или пустой ящик)" % (dest, _no))
    if ws and ws[0].lower() == "отказ":
        return occupation.command(data, bot, ws, kv, send=handles.ctl.send)
    if ws and ws[0].lower() in STOP:
        return occupation.command(data, bot, ["стоп"] + ws[1:], kv, send=handles.ctl.send)
    if ws and ws[0].lower() in ("потом", "later", "позже"):
        return _later(data, bot, ctx, ws[1:], kv)
    if not ws:
        rows = []
        for tid, t in list(skilltree.TREES.items()):      # a tree's look may load a module of trees (no RuntimeError)
            if getattr(t, "hidden", False):
                continue
            p = skilltree.ready(ctx, tid, 1, ctx.rt)
            mark = "есть" if p["done"] else "можно" if p["leaf"] and p["steps"] <= 2 else "почти" if p["leaf"] else "далеко"
            rows.append("- %s — %s" % (tid, mark))
        return "Деревца (хочу <цель> [N] — посмотреть; … да — начать):\n" + "\n".join(rows)
    go = ws[-1].lower() in YES
    if go:
        ws = ws[:-1]
        import errandguard
        no = errandguard.refusal(data, bot, {"от": said_by})
        if no:
            raise Fail(no)
    word, n = _count(" ".join(ws))
    hit = skilltree.find(word, data)
    if hit is None:
        raise Fail(skilltree.unknown(word, data))
    if hit[0] == "item":
        import recipebook
        return recipebook.natural_words(hit[1], hit[2]) or (
            "Деревца «%s» нет; это вещь игры: %s (%s). Путь к ней — дело расчёт what=%s n=%d, начать — дело цель what=%s n=%d"
            % (word, hit[2], hit[1], hit[1], n, hit[1], n))
    if hit[0] == "occupation":
        return "Это занятие: занятие %s [минут] 'почему'" % hit[1]
    if hit[0] == "building":
        return skilltree.building_words(word, hit[1])
    # The goal checked by the graph before it begins (goals.check: skilltree.ready, the body weighed against the chain —
    # its food, the night — 01.11); a goal with no way from here explained from its root («меди не знаю, где взять»).
    import goals
    chk = goals.check(ctx, ctx.rt, word, n, data)
    tid, plan, chain = chk["tid"], chk["plan"], chk.get("chain") or {}
    n = chk.get("n") or n                   # (ore: with its stock — goals.check, skilltree.stock_n)
    said = (". " + chain["words"]) if chain.get("words") else ""
    if not go:
        if plan["done"]:
            return plan["words"]
        if not plan["leaf"]:
            return chk["words"]
        return plan["words"] + said + (". Готово, когда: %s. Начать: хочу %s %d да" % (goals.sign(tid, n), tid, n)
                                       if not chain.get("refuse") else "")
    if plan["done"] and not dest:
        ended = occupation.end_met(data, bot, tid, n, plan["words"])    # (the same goal still running: it is over)
        return "%s. %s" % (plan["words"], ended) if ended else plan["words"]
    if not chk["ok"] and not (dest and plan["done"]):
        raise Fail(chk["words"])
    return goals.begin(data, bot, ctx, tid, n, kv, send=handles.ctl.send, chk=chk)[1]


def _later(data, bot, ctx, ws, kv):
    """`хочу потом …`: what waits after the goal — the list, an item put in (checked by the graph first), one taken off."""
    import goals
    if not ws:
        rows = goals.later_words(data, bot)
        return ("Потом (начнётся само, когда тело освободится): " + rows) if rows else \
            "В «потом» пусто. Положить: хочу потом <цель> [N] [для=<кто>]"
    w0 = ws[0].lower()
    if w0 in ("убрать", "снять", "стоп", "удалить", "вычеркнуть"):
        try:
            k = int(ws[1])
        except (IndexError, ValueError):
            raise Fail("какой пункт? хочу потом убрать N — список: хочу потом")
        it = goals.drop_later(data, bot, k)
        if it is None:
            raise Fail("нет такого пункта: %d — список: хочу потом" % k)
        return "из «потом» убрано: %s%s" % (goals.item_words(it), (". Это ждал(а) %s — скажи сам(а), что не сделаешь"
                                                                    % it["for"]) if it.get("for") else "")
    word, n = _count(" ".join(ws))
    who = str(kv.get("для") or kv.get("for") or "").strip(" '\"«»") or None
    chk = goals.check(ctx, ctx.rt, word, n, data)
    if chk["kind"] == "occupation":
        item = {"what": chk["key"], "arg": ""}
    elif chk["kind"] == "tree":
        if chk.get("done"):
            return chk["words"]
        if not chk["ok"]:
            raise Fail(chk["words"])
        item = {"what": "цель", "arg": goals.arg_of(chk["tid"], n)}
    else:
        raise Fail(chk["words"])
    item.update({"for": who, "src": "просьба" if who else "сам"})
    k = goals.add_later(data, bot, item)
    return "в «потом» %d-м: %s — начнётся само, когда тело освободится%s" % (
        k, goals.item_words(item), "; готово, когда: %s" % goals.sign(chk["tid"], n) if chk["kind"] == "tree" else "")
