"""Handle of the village's building style (stylework.py): what the village builds in, to see.

  стиль                                   the style now, what the village has, every option with how many huts it makes

22.11.2026: стиль пересматривает архитектор — residents build by the style; they neither choose nor review it. Any
words after «стиль» get the plain answer that it is not changed by hand (REFUSAL).
"""
import handles
from handles import Fail, handle
import stylework

# read by residents (help стиль, the answers): no word of who looks at the style (speechcheck.system_words,
# internalroles.word) — not the module's docstring
HELP = ("стиль — стиль деревни: в чём строить новые постройки (стены, крыша, пол, фундамент, форма крыши), что есть в "
        "деревне и на сколько изб хватит. Стиль деревни пересматривается сам, раз в неделю; строй по нему.")
REFUSAL = "стиль деревни теперь пересматривается сам, раз в неделю; строй по нему — `стиль` покажет"


def _ctx():
    import ctl
    import routine
    return routine.Ctx(handles.data(), int(handles.me()["id"]), ctl.bots_list())


@handle("стиль", "", "стиль деревни: в чём строить, что есть и на сколько изб хватит",
        who="all", help=HELP, aliases=("style",))
def h_style(words, kv):
    if words or kv:
        return REFUSAL
    ctx = _ctx()
    if not ctx.v:
        raise Fail("стиль — дело деревни, а ты живёшь не в деревне")
    return stylework.describe(stylework.facts(ctx.data, ctx.vid))
