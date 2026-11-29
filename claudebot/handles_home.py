"""The agents' handle of their bed (13.10 e59): see the beds round about and whose they are, take a free one — a way to
find it themselves, not an answer given (the player: «узнай сам у других жителей, какая кровать ещё не занята, и
занимай её»). The code does the looking (the mod's find), the board keeps whose bed is whose (beds.py)."""
import math

import handles
from handles import Fail, handle


def _me():
    e = handles.me()
    return int(e["id"]), e.get("name") or str(e["id"])


def _beds_round(r=24):
    """[(head [x, y, z], code)] of the beds within r of the bot (the mod's find; each bed once, by its head)."""
    import beds
    import macros
    seen, out = set(), []
    for x, y, z, code in macros.found("bed-", r, 40):
        head = beds.head_of(code, [x, y, z])
        if tuple(head) in seen:
            continue
        seen.add(tuple(head))
        out.append((head, code))
    return out


@handle("кровать", "[свободная | x,y,z]",
        "моя кровать: где она; кровати рядом и чьи; занять свободную",
        aliases=("bed", "кровати", "постель"),
        help="""Где спать — своя кровать (без неё ночёвка у костра, а sleep без кровати ложит в чужую):
  кровать                  моя кровать и кровати рядом (24 м) — чьи, какие свободны
  кровать свободная        занять ближнюю свободную (не чужую, не кровать игрока)
  кровать 511824,116,511731   занять эту, если она ничья
Потом sleep сам ведёт в свою кровать. Кровать из сумки в дом — умение `поставить кровать [в доме N | x,y,z]`.""")
def h_bed(words, kv):
    import beds
    bot, name = _me()
    data = handles.data()
    mine = beds.bed_of(data, bot)
    owners = beds.taken(data)
    word = str(words[0]).lower() if words else ""
    if not word:
        try:
            round_ = _beds_round()
        except Exception as ex:      # noqa: BLE001
            round_, err = [], str(ex)
        else:
            err = None
        rows = []
        for head, code in round_:
            who = owners.get(tuple(head))
            rows.append("%s — %s" % (" ".join(map(str, head)), "твоя" if mine and tuple(head) == tuple(mine) else who or "свободна"))
        return "Моя кровать: %s. Рядом: %s" % (" ".join(map(str, mine)) if mine else "нет (кровать свободная — занять)",
                                               "; ".join(rows) if rows else ("не вижу кроватей в 24 м" + (" (%s)" % err if err else "")))
    if word in ("свободная", "free", "занять", "свободную"):
        if mine:
            return "у меня есть своя кровать: %s" % " ".join(map(str, mine))
        here = (handles_state(bot).get("bot") or {}).get("pos")
        free = [(head, code) for head, code in _beds_round() if tuple(head) not in owners]
        if not free:
            raise Fail("свободных кроватей в 24 м нет — скажи игроку или ночуй у костра")
        if here:
            free.sort(key=lambda hc: math.dist([hc[0][0], hc[0][2]], [here[0], here[-1]]))
        why = beds.set_bed(data, bot, name, free[0][0])
        if why:
            raise Fail(why)
        return "теперь моя кровать: %s. Спать: sleep (сам дойдёт до неё)" % " ".join(map(str, free[0][0]))
    parts = [p for p in str(word).replace(",", " ").split() if p.lstrip("-").isdigit()]
    if len(parts) != 3:
        raise Fail("кровать | кровать свободная | кровать x,y,z")
    pos = [int(v) for v in parts]
    import beds as b2
    why = b2.set_bed(data, bot, name, pos)
    if why:
        raise Fail(why)
    return "теперь моя кровать: %s" % " ".join(map(str, pos))


CELLAR_ORDERS = ("`cellar open|close` — открыть/закрыть заслонку погреба; `cellarput <код сосуда>` — поставить сосуд в погреб; "
                 "`cellarclear` — вынести из погреба всё, что не еда; еду в сосудах несёт `crockstore`, берёт `crockget`; "
                 "строить и достраивать погреб — «хочу погреб»")


@handle("погреб", "",
        "погреб деревни: есть ли, в каком состоянии, и какими приказами им пользоваться",
        aliases=("cellars",),
        help="""«погреб» — не приказ телу, а справка: есть ли погреб деревни и в каком он состоянии, и приказы для него
(e215: агент слал «погреб» приказом — «unknown order»). Сами приказы: """ + CELLAR_ORDERS + ".")
def h_cellar_word(words, kv):
    try:
        import macros
        cel = (macros.board().get("done") or {}).get("cellar")
    except Exception:        # noqa: BLE001 — no board, no village: the orders are still the answer
        cel = None
    return cellar_words(cel) + ". Приказы: " + CELLAR_ORDERS + ". Подробнее: help погреб."


CELLAR_STATES = {"dig": "копают (ещё не готов)", "line": "выкопан, обкладывают кирпичом (ещё не готов)",
                 "vessels": "готов и пока открыт: в него ставят сосуды для еды"}


def cellar_words(cel):
    """The village cellar's state in words. 19.11 «Проба» e232: «состояние «sealed»» was read as a lid that would not come
    off — Гостомысл opened it twice («dug 2 of 2»), saw «sealed» again and called the overseer; «sealed» is the finished
    cellar shut, as it should be."""
    if not isinstance(cel, dict) or not cel.get("state"):
        return "погреба деревни на доске пока нет"
    state = cel.get("state")
    if state != "sealed":
        return "погреб деревни: " + CELLAR_STATES.get(state, "«%s»" % state)
    if cel.get("door") and not cel.get("seal"):
        return ("погреб деревни: готов, вход — дверь у %s (открывается и закрывается, как обычная; закрытая держит холод)"
                % " ".join(str(v) for v in cel["door"][:3]))
    head = "погреб деревни: готов и закрыт заслонкой — так и надо, закрытый он холодит"
    try:
        import cellartree
        import ctl

        class _Ctx:
            data = ctl.data_path()
        if cellartree.seal_open(_Ctx(), cel):
            head = ("погреб деревни: готов, но заслонки в проходе сейчас нет (по переписи) — открыт и не холодит; закрыть — "
                    "`cellar close` (не закроется, пока внутри кто-то есть)")
    except Exception:        # noqa: BLE001 — no census: the board's word
        pass
    return (head + ". Еду класть и брать открывать не нужно: putaway, restock, getfood, crockstore, crockget сами снимают "
            "заслонку и закрывают за собой; `cellar open` — только если спуститься самому")


def handles_state(bot):
    import ctl
    return ctl.read_json(ctl.bot_path("state", bot)) or {}
