"""Проверка дел по факту в словах (deedcheck.py, 23.10): что взято, что по сумке и событиям сделано, снять."""
import deedcheck
from handles import handle, data, me, Fail


@handle("проверь", "[снять N 'почему' | цель '<что, сколько, кому/куда>' | вещи [снять [N]]]",
        "мои дела, сверенные с фактами: что не сделано; снять — не возьмусь; вещи — что игрок дал под поручение, я держу",
        aliases=("проверка", "deeds"))
def check_deeds(words, kv):
    """Просьбы игроков («переплавь всё серебро», «отдай мне мясо», «сложи сено в амбар», «сделай 3 кирки») и свои
    обещания код запоминает сам и сверяет с сумкой и событиями: скажешь «готово», а не сделано — слова не уйдут, придёт
    замечание по фактам. Без слов — список и что осталось; «снять N 'почему'» — не возьмёшься (скажи это и игроку);
    «цель '<слова>'» — записать своё дело для проверки самому."""
    d, bot = data(), me()["id"]
    if not words:
        return "\n".join(deedcheck.lines(d, bot))
    if words[0] == "вещи":
        # what a player gave for an errand and the resident keeps for it (errandhold.py, 16.11 «Проба» Путята): the list;
        # «снять [N]» — not taken on, or done another way (tell the player straight): the thing is ordinary again
        import errandhold
        if len(words) > 1 and words[1] == "снять":
            gone = errandhold.drop(d, bot, words[2] if len(words) > 2 else None)
            if not gone:
                raise Fail("нет такой вещи под поручение (проверь вещи — список)")
            return "снято: %s — скажи %s прямо, что с вещью" % ("; ".join(errandhold.line(r) for r in gone),
                                                               gone[0].get("who") or "игроку")
        rows = errandhold.lines(d, bot)
        return "\n".join(rows) if rows else "вещей под чужое поручение сейчас нет"
    if words[0] == "снять":
        if len(words) < 2:
            raise Fail("снять N 'почему' — номер из списка «проверь»")
        it = deedcheck.drop(d, bot, words[1], " ".join(words[2:]).strip())
        if it is None:
            raise Fail("нет дела №%s (проверь — список)" % words[1])
        return "снято с проверки: %s — скажи %s прямо, что не возьмёшься и почему" % (it.get("text"), it.get("who") or "тем, кому обещал")
    if words[0] == "цель":
        text = " ".join(words[1:]).strip()
        g = deedcheck.capture(d, bot, text, kv.get("for"), src="сам", own=False)
        if not g:
            raise Fail("не понял, что проверять: нужны действие и вещь, например «переплавить всё серебро», «отдать "
                       "соседу 5 брёвен» (give — кому), «сложить сено в амбар», «сделать 3 кирки»")
        return "записано для проверки: %s — %s%s%s" % (g["kind"], g["thing"]["label"], " ×%d" % g["n"] if g.get("n") else "",
                                                      " → %s" % g["to"] if g.get("to") else "")
    raise Fail("проверь | проверь снять N 'почему' | проверь цель '<что>'")
