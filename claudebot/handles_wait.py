"""ждать: what the resident waits for, held by the code — the body stays free (waitfor.py; 22.11, the audit's A2)."""
import handles
from handles import handle, Fail

HELP = '''Ждать, не занимая тело: оно тем временем работает, а событие само разбудит тебя, когда дождёшься.
  ждать <имя> [N мин]        человек подойдёт (8 м) или заговорит с тобой; он уже рядом — ждёшь его слова
  ждать утро                 наступит утро (то же — ждать рассвет)
  ждать <N> мин              пройдёт столько настоящих минут
  ждать печь | яму | процесс первая твоя горящая работа готова или погасла
  ждать                      чего ждёшь сейчас
  ждать стоп                 больше не ждать
Срок — 20 мин (для печи и утра — до их конца), самое большее 60; вышел — придёт «не дождался» с тем, как дела.
Новое ожидание заменяет прежнее. Постоять несколько секунд на месте — это `wait`.'''


@handle("ждать", "<имя> | утро | N мин | печь | стоп",
        "ждать кого или чего, не занимая тело: разбудит событие", who="all", help=HELP)
def h_wait(words, kv):
    import waitfor
    if words and str(words[0]).lower() in ("помощь", "help", "как"):
        return HELP
    try:
        return waitfor.command(handles.data(), handles.me()["id"], words, kv)
    except ValueError as why:
        raise Fail(str(why))
