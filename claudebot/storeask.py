"""An agent's question about the stores, answered by what that resident knows (storeknow.answering). It sat in
storeknow.py (layer 1 «foundation»): resolving the command's name reaches the macros and the handles, which sit above it."""
import contextlib
import os

import storeknow
import stocks


def is_question(verb, args):
    """(is it words, the command's own name) for a command as the agent typed it."""
    name = verb
    try:
        import handles
        import macros
        if verb not in macros.names():
            handles.load()
            name = handles.ALIASES.get(verb, verb) if verb not in handles.HANDLES else verb
    except Exception:      # noqa: BLE001 — a command of neither: by its own word
        pass
    plain = [str(a).lower() for a in args if not str(a).startswith("--") and "=" not in str(a)]
    if name == "склады" and plain[:1] and plain[0] in ("осмотреть", "заглянуть"):
        return False, name
    if name == "дело":
        return not args or bool(plain[:1]) and plain[0] in ("расчёт", "расчет", "цепочка", "отчёт", "отчет"), name
    if name == "хочу":
        return not (plain and (plain[-1] in storeknow.YES or plain[0] in ("стоп", "stop", "отказ", "снять"))), name
    return name in storeknow.ASKS or name in storeknow.ASKS_BARE and not args, name


@contextlib.contextmanager
def answering(verb, args):
    """Around one command of an agent's bot.py (CLAUDEBOT_ID_PREFIX=a): a question is answered by what it knows. The
    routine, the admin and the overseer come with other prefixes and get the census."""
    if os.environ.get("CLAUDEBOT_ID_PREFIX") != "a":
        yield
        return
    try:
        ask, name = is_question(verb, args)
        data, bot = stocks.ctl.data_path(), os.environ.get("CLAUDEBOT_BOT")
        ask = ask and bool(bot)
        seen = storeknow.view(data, bot) if ask else None
    except Exception:      # noqa: BLE001 — no census, no looks: a question still never reads the census of the closed
        ask, name, data, bot, seen = verb in storeknow.ASKS, verb, stocks.ctl.data_path(), os.environ.get("CLAUDEBOT_BOT"), {}
    if not ask:
        yield
        return
    with stocks.knowing(data, bot, seen):
        yield
        if name in storeknow.COUNTS:
            said = storeknow.note(data)
            if said:
                print("(о складах —" + said[2:-1] + ": внутрь — склады осмотреть)")
