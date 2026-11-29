"""The soul's memory and self (soulmem.py; docs/soul.md «Память», «Я»), as the resident's own verbs:

  запомнить '<своими словами>' [важно=1..5] [здесь | место=здесь | место=<имя> | at=N | at=взгляд | pos=x,y,z] [от=<имя>]
  вспомнить [<о чём>]          what it remembers about it (top 5, how long ago, from whom)
  забыть N ['почему']          strike memory N out (came and saw it is not so)
  память                       the freshest and the strongest
  я                            who I am (brain/self.md)
  я '<текст>'                  rewrite who I am, whole

20.10: «Это не должно быть кодом и автоматизацией» — the resident decides what to remember and in which
words; these verbs only write it down and read it back. They touch only its own files and never move the body, so they
go through always (body=False), in a talk turn too. They are only for a resident in the soul's mode (who=SOUL): for
the others they do not exist, and their «запомнить» stays the alias of `место` (handles_errands.py).
"""
import math

import handles
from handles import Fail, handle
import soulmem

HERE_WORDS = ("здесь", "тут", "here")
SOUL = ("soul",)


def _me():
    e = handles.me()
    return e["id"], bool(e.get("female"))


def _g(fem, he, she):
    return she if fem else he


def _place(data, bot, kv, words):
    """Where the body binds the memory: (pos or None, place name or None, the words left). «здесь» — where it stands;
    at=N / at=взгляд — a thing of its scene or where the speaker looks (scene.py); pos=x,y,z; место=<имя> — one of its
    own places by name (places.py), the name kept with the memory."""
    pos, name = None, None
    if words and str(words[-1]).lower() in HERE_WORDS:
        words, here = words[:-1], True
    elif words and str(words[0]).lower() in HERE_WORDS:
        words, here = words[1:], True
    else:
        here = False
    where = kv.get("место") or kv.get("place")
    if where is not None and str(where).lower() in HERE_WORDS:
        here, where = True, None
    if kv.get("at") is not None:
        token = str(kv["at"])
        try:
            import scene
        except ImportError:
            raise Fail("номера вещей сцены пока не работают — скажи «здесь» (где стоишь) или место=<имя>")
        got = scene.resolve_at(data, bot, token)
        if isinstance(got, dict):
            pos, name = got.get("pos"), got.get("name") or got.get("what") or got.get("label")
        elif isinstance(got, (list, tuple)) and len(got) >= 3:
            pos = list(got[:3])
        if not pos:
            raise Fail("не знаю, что это: at=%s — номер вещи из «Сейчас» или взгляд" % token)
    elif isinstance(kv.get("pos"), list) and len(kv["pos"]) >= 3:
        pos = kv["pos"][:3]
    elif kv.get("pos") is not None:
        raise Fail("pos=x,y,z — три числа через запятую; проще сказать «здесь» или at=N")
    elif here:
        pos = soulmem.body_pos(data, bot)
        if not pos:
            raise Fail("не знаю, где я сейчас (тела нет в мире) — запомни без места")
    if where:
        name = str(where)
        if pos is None:
            try:
                import places
                pos = places.find(data, bot, name)
            except Exception:      # noqa: BLE001 — the name alone is enough
                pos = None
    return ([math.floor(float(v)) for v in pos[:3]] if pos else None), name, words


def _importance(kv):
    v = kv.get("важно", kv.get("важность", kv.get("importance")))
    if v is None:
        return 3
    if isinstance(v, (int, float)):
        return max(1, min(5, int(v)))
    low = str(v).lower()
    return 5 if low.startswith(("очень", "оч")) else 1 if low.startswith(("мало", "немн", "чуть")) else 3


@handle("запомнить", "'<своими словами>' [важно=1..5] [здесь | место=<имя> | at=N] [от=<имя>]",
        "запомнить своими словами, что видел, узнал, понял или услышал; «здесь» или at=N — тело запомнит место", who=SOUL,
        help="""Твоя память — только то, что ты сам решил запомнить, своими словами:
  запомнить 'грибная поляна у березняка за ручьём' важно=4 здесь
  запомнить 'на том берегу пасутся козы' at=3        третья вещь из «Сейчас» (at=взгляд — куда смотрит говорящий)
  запомнить '<Имя> не любит рыбу' важно=2
  запомнить 'у старой мельницы есть глина' от=<Имя>    услышал от другого (слух может быть неправдой)
важно=1 — мелочь, забудется скоро; 3 — обычное; 5 — не забуду никогда. Место тело держит само, без координат.
Вспомнить — «вспомнить <о чём>»; увидел, что не так, — «забыть N» и запомнить заново.""")
def h_remember(words, kv):
    bot, fem = _me()
    data = handles.data()
    pos, name, words = _place(data, bot, kv, [str(w) for w in words])
    text = " ".join(words).strip(" '\"")
    if not text:
        raise Fail("что запомнить? своими словами: запомнить 'грибная поляна у березняка' здесь")
    source = kv.get("от") or kv.get("source") or kv.get("from")
    kind = kv.get("что") or kv.get("вид") or kv.get("kind")
    m, refreshed = soulmem.remember(data, bot, text, importance=_importance(kv), pos=pos, place_name=name,
                                    source=str(source) if source else None, kind=str(kind) if kind else None)
    if refreshed:
        return "Это я уже помню (№%s) — освежил%s в памяти." % (m["id"], _g(fem, "", "а"))
    extra = []
    if m.get("source") and m["source"] != soulmem.OWN:
        extra.append("со слов %s" % m["source"])
    if m.get("pos"):
        extra.append("место тоже")
    return "%s (№%s%s)." % (_g(fem, "Запомнил", "Запомнила"), m["id"], (", " + ", ".join(extra)) if extra else "")


@handle("вспомнить", "[<о чём>]", "вспомнить, что знаешь сам или слышал от других о чём-то (без слов — что помнишь)",
        who=SOUL, help="""  вспомнить грибы       что помню о грибах: давно ли, сам видел или кто рассказал, далеко ли
  вспомнить <Имя>       что знаю о нём (о ней) и что говорил(а)
  вспомнить             самое свежее и самое крепкое (то же, что «память»)
Старое и неважное забывается; что вспоминаешь — крепнет.""")
def h_recall(words, kv):
    bot, _ = _me()
    data = handles.data()
    q = " ".join(str(w) for w in words).strip(" '\"")
    if not q:
        return h_memory([], {})
    rows = soulmem.recall(data, bot, q, k=5, near_pos=soulmem.body_pos(data, bot))
    if not rows:
        return "Не помню ничего про «%s»." % q
    return "\n".join("№%s %s%s" % (r["id"], r["line"], (" (%s)" % r["where"]) if r.get("where") else "") for r in rows)


@handle("забыть", "N ['почему']", "вычеркнуть воспоминание N: пришёл, а там не так (номер — из «вспомнить» или «память»)",
        who=SOUL)
def h_forget(words, kv):
    bot, fem = _me()
    data = handles.data()
    ws = [str(w) for w in words]
    n = str(kv.get("n") or (ws[0] if ws else "")).lstrip("№#")
    if not n.isdigit():
        raise Fail("забыть <номер> ['почему'] — номер из «вспомнить» или «память»")
    m = soulmem.forget(data, bot, int(n), " ".join(ws[1:]))
    if not m:
        raise Fail("№%s такого не помню" % n)
    return "%s №%s: %s" % (_g(fem, "Забыл", "Забыла"), n, m["text"][:80])


@handle("забыть-везде", "'<слово>' [да]", "убрать слово из ВСЕЙ своей памяти разом: memory.md, «я», дневник, воспоминания, план дня "
        "(без «да» — только показать, что уйдёт)", aliases=("forget-all",))
def h_forget_everywhere(words, kv):
    """`забыть-везде Старик` — what holds the word (sentences of memory.md and «я», diary lines, memories, plan items);
    `забыть-везде Старик да` — takes it out of all of them at once (memories.jsonl too: its recalls would otherwise put the
    fact back into memory.md). A copy of what changed stays in brain/forget-backup/. The word: at least three letters."""
    import memguard
    ws = [str(w) for w in words]
    go = bool(ws) and ws[-1].lower() in ("да", "yes", "go")
    word = " ".join(ws[:-1] if go else ws).strip()
    if not word:
        raise Fail("забыть-везде '<слово>' [да] — без «да» покажу, что уйдёт")
    try:
        found = memguard.forget_everywhere(handles.data(), handles.me()["id"], word, apply=go, why=str(kv.get("почему") or ""))
    except ValueError as ex:
        raise Fail(str(ex))
    if not found:
        return "«%s» нигде в памяти не нашла — нечего убирать" % word
    rows = ["%s (%d): %s" % (f, len(v), " | ".join(x[:70] for x in v[:3])) for f, v in found.items()]
    return ("Убрано отовсюду:\n" if go else "Уйдёт (скажи «забыть-везде '%s' да», если так):\n" % word) + "\n".join(rows)


@handle("сцена", "", "что вокруг сейчас, словами: время, погода, где ты и что видно — с номерами для at=N", who=SOUL)
def h_scene(words, kv):
    # 23.10 census: «сцена» was in the soul's FREE words, and nothing answered it — it went to the mod as an unknown order.
    import scene
    text, _items = scene.scene_text(handles.data(), handles.me()["id"])
    return text


@handle("память", "", "что помнишь: самое свежее и самое крепкое, с номерами", who=SOUL)
def h_memory(words, kv):
    bot, fem = _me()
    data = handles.data()
    count, fresh, strong = soulmem.overview(data, bot)
    if not count:
        return ("Пока ничего не %s. Запомнить: запомнить '<своими словами>' [важно=1..5] [здесь]"
                % _g(fem, "запомнил", "запомнила"))
    out = ["Помню %d." % count, "Свежее:"] + ["№%s %s" % (m["id"], soulmem.line_of(data, bot, m, fem=fem)) for m in fresh]
    if strong:
        out += ["Крепко:"] + ["№%s %s" % (m["id"], soulmem.line_of(data, bot, m, fem=fem)) for m in strong]
    return "\n".join(out)


@handle("я", "['<кто я — целиком>']", "кто я: без слов — прочесть; с текстом — переписать целиком (до 2500 знаков)",
        who=SOUL, help="""Это ты своими словами: характер, что ценишь, что любишь и не любишь (еда, места, работа), чего боишься,
о чём мечтаешь, как хочешь жить и с кем, как говоришь. Переписываешь целиком — прежнее сохранится в истории:
  я
  я 'Я <твоё имя>. Люблю землю и тишину…'""")
def h_self(words, kv):
    bot, fem = _me()
    data = handles.data()
    text = " ".join(str(w) for w in words).strip()
    if not text:
        cur = soulmem.self_text(data, bot)
        return cur or "Ты ещё не %s, кто ты. Напиши: я '<кто я, своими словами>'" % _g(fem, "написал", "написала")
    try:
        n = soulmem.write_self(data, bot, text)
    except ValueError as e:
        raise Fail(str(e))
    return "%s, кто я (%d знаков)." % (_g(fem, "Записал", "Записала"), n)
