"""Занятие — the soul's own choice of what its body does and why (occupation.py; docs/soul.md «Занятие», 20.10:
«Каждый непись — это личность, а не роль»). Only for a resident in soul mode (claudebots/N/soul.json {"on": true})."""
import handles
from handles import handle, Fail

HELP = '''Чем занято твоё тело — выбираешь ты сам, с причиной. Тело делает это умениями (рыбачит, рубит, строит…), пока
дела есть или не выйдет время; кончилось или не вышло — узнаешь итог словами.
  занятие                          что сейчас и какие занятия бывают
  занятие <что> [минут] 'почему'   взяться за занятие (по умолчанию 30 мин, от 5 до 240)
  занятие в гости <имя> [минут] 'почему'     доска <пункт> — пункт доски деревни
  занятие стоп ['почему']          бросить (тело освобождается сразу)
  занятие готово                   хватит: закончено
Свой приказ телу (goto, craft, …) тоже прерывает занятие: ты взялся за другое сам.
Цель, которую поставил староста, сам не снимаешь (смотри «цель»): тело ведёт её; отказаться — цель отказ '<почему>'.'''

GOAL_HELP = '''Цель, которую тебе поставил староста: тело ведёт её шаг за шагом — ходит далеко за нужным, берёт со
склада, просит и отдаёт соседям; это путь цели, а не сбой. Говорить, есть, отвечать людям, свои приказы телу — можно
(потом тело само вернётся к цели); ночью цель идёт, как днём.
  цель                       что за цель, кто поставил, что тело делает сейчас
  цель отказ '<почему>'      отказаться: цель снята, твои слова уходят старосте'''


def _send(order):
    import ctl
    return ctl.send(order)


def _kv(kv):
    """kv for occupation.command with «_by» — who set the occupation (occupation.setter: «от=…»); none — the resident."""
    import occupation
    by = occupation.setter(kv)
    out = {k: v for k, v in kv.items() if k != "_by"}
    if by:
        out["_by"] = by
    return out


@handle("занятие", "[что] [минут] 'почему' | стоп ['почему'] | готово",
        "чем заняться телом и зачем (рыбалка, дрова, дом, роль, в гости <имя>…); без слов — что сейчас и что бывает",
        who="soul", help=HELP, aliases=("occupation",))
def h_occupation(words, kv):
    import occupation
    if words and str(words[0]).lower() in ("помощь", "help", "как"):
        return HELP
    if words and str(words[0]).lower() not in ("стоп", "готово", "отказ", "stop", "done"):
        import errandguard              # (an errand «от=<игрок>» only from a line said to this resident)
        no = errandguard.refusal(handles.data(), handles.me()["id"], kv)
        if no:
            raise Fail(no)
    out = occupation.command(handles.data(), handles.me()["id"], words, _kv(kv), send=_send)
    if out.startswith("нельзя: "):
        raise Fail(out[len("нельзя: "):])
    return out


@handle("цель", "[отказ '<почему>']",
        "цель от старосты: что тело ведёт и зачем; отказаться — цель отказ '<почему>' (уходит старосте)",
        who="soul", help=GOAL_HELP)
def h_goal(words, kv):
    import occupation
    data, bot = handles.data(), handles.me()["id"]
    w0 = str(words[0]).lower() if words else ""
    if w0 in ("помощь", "help", "как"):
        return GOAL_HELP
    if w0 in ("отказ", "отказаться", "стоп"):
        out = occupation.command(data, bot, ["отказ"] + list(words[1:]), {k: v for k, v in kv.items() if k != "_by"},
                                 send=_send)
        if out.startswith("нельзя: "):
            raise Fail(out[len("нельзя: "):])
        return out
    if occupation.elder_goal(occupation.load(data, bot)) is None:
        return (occupation.line(data, bot) or "занятия нет") + "\nЦели от старосты нет; свою цель — хочу <цель> [N] да."
    return occupation.line(data, bot)


PROC_HELP = """Что идёт само, пока ты занят(а) другим: печи обжига, угольные ямы, сыродутные печи деревни (их ведёт мод — claudebots/works.json),
и твои цели, отложенные, пока их работа горит.
  процессы              что горит, до какого часа, что внутри; что готово и как забрать; твои отложенные цели
  процессы бросить N    забыть отложенную цель N (из списка) — тело к ней само не вернётся
Заложил(а) печь или яму — стоять рядом не нужно: цель, которой нужно обожжённое или уголь, откладывается сама, а когда мод скажет
«готово», тело вернётся к ней (забрать и дальше). Пока горит — делай другое: рубить, копать глину, лепить, огород."""


@handle("процессы", "[бросить N]", "что горит само; отложенные цели",
        who="all", help=PROC_HELP, aliases=("процесс", "горит"))
def h_processes(words, kv):
    import parked
    data, bot = handles.data(), handles.me()["id"]
    w0 = str(words[0]).lower() if words else ""
    if w0 in ("помощь", "help", "как"):
        return PROC_HELP
    if w0 in ("бросить", "забыть", "снять"):
        try:
            i = int(words[1])
        except (IndexError, ValueError):
            raise Fail("процессы бросить N — N из списка `процессы`")
        goals = parked.rows(data, bot)
        if 1 <= i <= len(goals) and goals[i - 1].get("by"):
            raise Fail("«%s» поставил(а) %s — молча не бросают; отказаться: цель отказ '<почему>' (уйдёт старосте)" % (
                parked.goal_words(goals[i - 1]), goals[i - 1]["by"]))
        g = parked.drop(data, bot, i)
        if g is None:
            raise Fail("отложенной цели %d нет — список: процессы" % i)
        return "забыто: отложенная цель «%s» — тело к ней само не вернётся" % parked.goal_words(g)
    return parked.lines(data, bot)
