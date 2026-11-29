"""`кто в игре [<имя>]` — who is in the game now (presence.py, 19.11). Frees nobody's body: free handles."""
import handles
from handles import handle

FILLER = {"в", "игре", "ли", "сейчас", "есть", "ещё", "еще", "игра", "онлайн", "ли?", "в?", "игре?", "online"}


@handle("кто", "в игре [<имя>] | брал [что]", "кто из игроков в игре; с именем — там ли, когда был; брал — журнал складов",
        help="""кто в игре — игроки в игре сейчас и те, кого нет (когда были в последний раз).
кто в игре <имя> — один игрок: в игре ли, а нет — когда был.
Список — от моста игры, обновляется раз в 2 секунды; не обновляется — «не знаю» (сервер выключен). Проверяй ПЕРЕД тем, как
спрашивать игрока разрешения или ждать его ответа: нет в игре — письмо дойдёт, когда он придёт, а ты не стой: делай, что
твоё, по правилам деревни, а вопрос отложи (`хочу потом …` для=<имя>). Жителей (ботов) это не касается: они — `люди`.""")
def h_presence(words, kv):
    import presence
    if words and str(words[0]).lower().strip("?") in ("брал", "брали", "взял", "взяла", "клал", "трогал"):
        import worldlog                 # «кто брал [что]» — журнал складов места (склады журнал)
        return worldlog.answer(handles.data(), int(handles.me()["id"]), words[1:])
    names = [w for w in (str(x).strip(" ?!.,") for x in words) if w and w.lower() not in FILLER]
    name = " ".join(names) or str(kv.get("игрок") or kv.get("кто") or kv.get("player") or "").strip()
    return presence.words(handles.data(), name or None)
