"""архитектор: the village's architect (village_architect.py, docs/village-architect.md) — a resident asks for a building in
words; the architect looks at the land, the houses, the stores and the village's plan, draws it, places it on the village's
layout and puts it on the board. The answer comes as a word from «Архитектор» a few minutes later."""
import os

from handles import handle, data, me, Fail, member

HELP = """архитектор '<что хочу построить и для чего>' [для=<кто>] [заказ=N]
    ВНУТРЕННИЙ инструмент проектирования. Это не персонаж мира. Не упоминай его, смотрителя или инженера в чате:
    сообщай игроку собственный замысел и реальные действия; технические ответы ниже не цитируй.
    попросить архитектора деревни нарисовать постройку: он сам выберет место на улице деревни, вид, материалы из того,
    что у деревни есть, и положит заказ с чертежом на доску; результат придёт внутренней заметкой (через несколько
    минут). Строит потом занятие «стройка» — чертёж уже готов, рисовать самому не нужно.
    для=<кто> — дом для другого жителя; заказ=N — нарисовать заказ доски N.
архитектор                     мои заявки и что с ними
архитектор отменить <заявка>   отменить свою ещё не начатую заявку
архитектор да|нет <заявка> [near=x,z]   ответ, когда архитектор не смог встать на названную точку: да — строить там,
                               где нарисовал; нет — закрыть, или near= — нарисовать заново у этой точки. Сперва спроси
                               того, кто назвал место (игрока, старосту)
Зови его, когда хочешь построить что-то настоящее (дом, мастерскую, склад, общий дом), а не мелочь."""


def _vid():
    v = member().get("village")
    return v if v is not None else "base"


@handle("архитектор", "'<что>'", "архитектор нарисует постройку и поставит на улицу", who="all", help=HELP,
        aliases=("architect", "зодчий"))
def h_architect(words, kv):
    import village_architect as va
    d = data()
    bot = me()
    vid = _vid()
    if not words or (len(words) == 1 and words[0] in ("заявки", "мои")):
        mine = [r for r in va.requests(d, vid) if str(r.get("by")) == str(bot["id"])][:5]
        if not mine:
            return "заявок архитектору нет: архитектор '<что построить>'"
        out = []
        for r in mine:
            st = {"queued": "ждёт", "working": "рисует", "done": "готово", "failed": "не вышло", "cancelled": "отменено",
                  "ask": "ждёт согласия на другое место"}.get(r.get("state"), r.get("state"))
            line = "%s «%s»: %s" % (r["id"], r.get("text"), st)
            if r.get("state") == "done":
                line += " — заказ №%s, чертёж %s" % (r.get("projectId"), r.get("plan"))
            if r.get("state") == "ask":
                mv = r.get("moved") or {}
                line += " — не на точке %s: %s; у %s (`архитектор да %s` / `архитектор нет %s [near=x,z]`)" % (
                    mv.get("near"), mv.get("why"), mv.get("at"), r["id"], r["id"])
            if r.get("error"):
                line += " — %s" % r["error"][:160]
            out.append(line)
        return "\n".join(out)
    if words[0] in ("отменить", "cancel") and len(words) >= 2:
        r = va.load_req(d, vid, words[1])
        if not r or str(r.get("by")) != str(bot["id"]):
            raise Fail("такой своей заявки нет (список — `архитектор`)")
        if not va.cancel(d, vid, words[1], "отменил(а) %s" % bot.get("name")):
            raise Fail("заявку %s уже рисуют или она готова — отменить нельзя" % words[1])
        return "заявка %s отменена" % words[1]
    if words[0] in ("да", "нет", "yes", "no") and len(words) >= 2:
        # The drawing that left the asked spot: the one who named the spot said yes or no (village_architect.agree).
        r = va.load_req(d, vid, words[1])
        if not r or str(r.get("by")) != str(bot["id"]):
            raise Fail("такой своей заявки нет (список — `архитектор`)")
        near = None
        if kv.get("near"):
            v = kv["near"] if isinstance(kv["near"], list) else str(kv["near"]).split(",")
            try:
                near = [int(float(v[0])), int(float(v[-1]))]
            except (ValueError, IndexError):
                raise Fail("near=x,z")
        try:
            return va.agree(d, vid, words[1], yes=words[0] in ("да", "yes"), near=near, who=bot.get("name"))
        except ValueError as ex:
            raise Fail(str(ex))
    if words[0] in ("заново", "redo") and len(words) >= 2:
        r = va.load_req(d, vid, words[1])
        if not r or str(r.get("by")) != str(bot["id"]):
            raise Fail("такой своей заявки нет (список — `архитектор`)")
        try:
            rid = va.redo(d, vid, words[1], who=bot.get("name") or "строитель")
        except ValueError as ex:
            raise Fail(str(ex))
        return "архитектор повторяет заявку %s с сохранёнными условиями" % rid
    text = " ".join(words).strip("'\" ")
    project = kv.get("заказ") or kv.get("project")
    if project is not None and not str(project).isdigit():
        raise Fail("заказ=<номер заказа доски>")
    for_ = kv.get("для") or kv.get("for")
    try:
        import archrequirements
        rid = va.request(d, vid, text, by=int(bot["id"]), by_name=bot.get("name"), for_=for_,
                         project=int(project) if project else None, requirements=archrequirements.construct(None, kv))
    except ValueError as e:
        # The real result in the turn, said so it is not taken for an order (25.11 «Проба» e297: Лука's «чертёж столовой
        # заказал» went in the same breath as this refusal).
        raise Fail("%s. Чертёж НЕ заказан: не говори, что заказал(а); людям — как есть, без слов о том, кто рисует" % str(e))
    queued = [r for r in va.requests(d) if r.get("state") in ("queued", "working")]
    return ("заявка проектирования %s принята: «%s»%s. Результат придёт внутренней заметкой через несколько минут; пока занимайся "
            "своим" % (rid, text, " (перед ней ещё %d)" % (len(queued) - 1) if len(queued) > 1 else ""))
